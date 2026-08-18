"""Drawdown metrics, every one read from the same reconstructed path.

Thirteen measurements, and none of them re-scans the equity curve: they all read
the :class:`~aqrp.statistics.drawdown.DrawdownAnalysis` the context built once. A
second scan would be a second implementation, and two implementations of "when did
the drawdown end" eventually disagree by one observation - which is the difference
between a recovery of two years and one of two years and a day.

**Depth and duration are separate families.** Maximum drawdown answers "how far
down"; the durations answer "for how long"; the Ulcer and pain indices answer both
at once. A report carrying only the first has said the least useful third of what
the path contains.

**Durations are in observations, not days, unless a convention was declared.** The
observation count is exact and needs nothing; the day count needs a mapping from
observations to time, which is the annualisation convention's. Both are registered,
and each says which it is.

**An unrecovered drawdown has no recovery time.** The recovery metrics read only
the episodes that actually regained their peak. Treating "still down" as
"recovered at the last observation" is the most flattering error available in this
family, and it is the one a naive implementation makes by default.

Complexity. Every metric here is ``O(1)`` or ``O(k)`` over the ``k`` reconstructed
episodes; the ``O(n)`` path scan happened once in the context.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_EQUITY = (MetricInput.EQUITY,)
_TIMED = (MetricInput.EQUITY, MetricInput.ANNUALISATION)


def _longest_observations(context: MetricContext) -> float | None:
    """Return the longest episode's length in observations.

    Args:
        context: The derived drawdown path.

    Returns:
        The count, or ``None`` when the curve never fell below a prior peak.
    """
    episode = context.drawdown().longest
    return None if episode is None else float(episode.total_observations)


def _longest_days(context: MetricContext) -> float | None:
    """Return the longest episode's length in days.

    Args:
        context: The derived drawdown path and the conventions.

    Returns:
        The elapsed span from peak to recovery in days, or ``None`` when the
        longest episode never recovered - an open episode has no total span, and
        reporting the span to the last observation would understate it.
    """
    episode = context.drawdown().longest
    if episode is None:
        return None
    seconds = episode.duration_seconds()
    return None if seconds is None else seconds / 86_400.0


def _recovery_observations(context: MetricContext) -> float | None:
    """Return the longest recovery, in observations.

    Args:
        context: The derived drawdown path.

    Returns:
        The count from trough to regained peak, or ``None`` when nothing recovered.
    """
    episode = context.drawdown().longest_recovery
    return None if episode is None else float(episode.recovery_observations)


def _deepest_decline(context: MetricContext) -> float | None:
    """Return how long the deepest episode took to fall, in observations.

    Args:
        context: The derived drawdown path.

    Returns:
        The count from peak to trough, or ``None`` when there was no episode.
    """
    episode = context.drawdown().deepest
    return None if episode is None else float(episode.decline_observations)


def _unrecovered(context: MetricContext) -> float | None:
    """Return how many episodes never regained their peak.

    Args:
        context: The derived drawdown path.

    Returns:
        The count, which is zero or one for a curve whose episodes are peak-to-peak
        by construction - but reported rather than assumed, because a caller
        reading it should not have to know that.
    """
    analysis = context.drawdown()
    if analysis.observations == 0:
        return None
    return float(sum(1 for episode in analysis.episodes if not episode.is_recovered))


def metrics() -> tuple[Metric, ...]:
    """Return every drawdown metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "drawdown.maximum",
            "maximum drawdown",
            (
                "the deepest fractional decline from a running peak, as a positive "
                "number; peaks are running maxima of the equity curve"
            ),
            lambda context: context.drawdown().maximum,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.current",
            "current drawdown",
            "the fractional decline below the running peak at the last observation",
            lambda context: context.drawdown().current,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.average",
            "average drawdown",
            (
                "the mean depth across the drawdown episodes, each weighted equally; "
                "the observation-weighted average is the pain index"
            ),
            lambda context: context.drawdown().average,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the curve never fell below a prior peak, so there is no episode",
        ),
        define(
            "drawdown.count",
            "drawdown episodes",
            "how many peak-to-peak excursions below a high-water mark occurred",
            lambda context: float(context.drawdown().count),
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.COUNT,
            requires=_EQUITY,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.unrecovered",
            "unrecovered episodes",
            "how many episodes had not regained their peak when the series ended",
            _unrecovered,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.COUNT,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.average_duration",
            "average drawdown duration",
            (
                "the mean episode length in observations, peak to regained peak; an open "
                "episode contributes its peak-to-trough length"
            ),
            lambda context: context.drawdown().average_duration,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.OBSERVATIONS,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the curve never fell below a prior peak, so there is no episode",
        ),
        define(
            "drawdown.longest",
            "longest drawdown",
            "the greatest episode length in observations, peak to regained peak",
            _longest_observations,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.OBSERVATIONS,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the curve never fell below a prior peak, so there is no episode",
        ),
        define(
            "drawdown.longest_days",
            "longest drawdown in days",
            (
                "the greatest episode span in days, peak to regained peak, from the "
                "observation instants; undefined for an episode that never recovered"
            ),
            _longest_days,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.DAYS,
            requires=(MetricInput.EQUITY, MetricInput.TIMESTAMPS),
            direction=Direction.LOWER,
            reason="the longest episode never recovered, so it has no total span",
        ),
        define(
            "drawdown.recovery_longest",
            "longest recovery",
            (
                "the greatest trough-to-peak length in observations, across the episodes "
                "that actually recovered"
            ),
            _recovery_observations,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.OBSERVATIONS,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="no drawdown episode regained its peak",
        ),
        define(
            "drawdown.decline_longest",
            "deepest episode decline",
            "how many observations the deepest episode took to fall from peak to trough",
            _deepest_decline,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.OBSERVATIONS,
            requires=_EQUITY,
            reason="the curve never fell below a prior peak, so there is no episode",
        ),
        define(
            "drawdown.time_underwater",
            "time underwater",
            "the share of observations spent strictly below a prior peak",
            lambda context: context.drawdown().time_underwater,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.ulcer_index",
            "Ulcer index",
            (
                "the root mean square of the drawdown path across every observation; "
                "penalises depth and duration together"
            ),
            lambda context: context.drawdown().ulcer_index,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.pain_index",
            "pain index",
            "the arithmetic mean of the drawdown path across every observation",
            lambda context: context.drawdown().pain_index,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the source holds no equity curve",
        ),
        define(
            "drawdown.deepest_depth",
            "deepest episode depth",
            "the depth of the deepest episode; equal to the maximum drawdown by construction",
            lambda context: (
                episode.depth if (episode := context.drawdown().deepest) is not None else None
            ),
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.FRACTION,
            requires=_EQUITY,
            direction=Direction.LOWER,
            reason="the curve never fell below a prior peak, so there is no episode",
        ),
        define(
            "drawdown.recovery_factor",
            "recovery factor",
            (
                "net profit divided by the maximum drawdown expressed in currency, that "
                "being the maximum fractional drawdown times initial equity"
            ),
            _recovery_factor,
            category=MetricCategory.DRAWDOWN,
            unit=MetricUnit.RATIO,
            requires=_EQUITY,
            direction=Direction.HIGHER,
            reason="the curve never fell below a prior peak, so the denominator is zero",
        ),
    )


def _recovery_factor(context: MetricContext) -> float | None:
    """Return net profit over the maximum drawdown in currency.

    Args:
        context: The observations and the derived drawdown path.

    Returns:
        The ratio, or ``None`` when there was no drawdown. The denominator is the
        maximum fractional drawdown scaled by initial equity rather than by the
        peak it occurred at, which is the common convention; the two differ once
        the account has grown, and the definition says which is used.
    """
    from aqrp.statistics.catalogue.support import ratio_or_policy  # noqa: PLC0415 - avoids a cycle

    maximum = context.drawdown().maximum
    if maximum is None:
        return None
    return ratio_or_policy(
        context, context.observations.net_pnl, maximum * context.observations.initial_equity
    )
