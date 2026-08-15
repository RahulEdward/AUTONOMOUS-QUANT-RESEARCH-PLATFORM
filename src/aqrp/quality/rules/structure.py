"""Structural rules: is this a series at all?

These check the *sequence* rather than the bars: ordering, duplication,
continuity. They come first because every other rule assumes their answers - a
spike detector run over unsorted bars measures returns between unrelated
instants, and a gap detector run over duplicates counts zero-length gaps.

**The gap classifier is the substantial one.** A gap in a market series is
usually not a fault: FX closes on Friday evening and reopens on Sunday, an
exchange shuts for a holiday, a broker's feed drops for ninety seconds. Calling
all of those "missing data" produces a report where the real problem is one line
in fourteen thousand.

So a gap is classified by its *shape*:

===================  =========================================================
Weekend              Spans a Saturday, or a Friday-close-to-Sunday-open window
Holiday              A whole non-weekend day or more, on a series that is
                     otherwise daily-regular
Broker               A few intervals, inside a trading day
Unexplained          Anything else - which is what actually needs looking at
===================  =========================================================

Classification is by calendar arithmetic, not by an exchange calendar: the
platform has no calendars until Module 008. That limit is stated in each rule's
docstring rather than hidden, and the classifier is deliberately conservative -
it calls a gap "unexplained" whenever it is not confident, because a false
"weekend" hides a real problem while a false "unexplained" merely asks someone
to look.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from aqrp.quality.findings import FindingKind, Severity
from aqrp.quality.rules.base import BaseRule

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.quality.findings import Finding
    from aqrp.quality.rules.base import RuleContext

__all__ = ["ContinuityRule", "OrderingRule", "structural_rules"]

#: Seconds in a day, for gap classification.
_DAY_SECONDS: Final[int] = 86_400

#: A gap at least this long, containing a Saturday, is a weekend break.
_WEEKEND_MINIMUM: Final[int] = int(1.5 * _DAY_SECONDS)

#: Numpy's day-of-week for Saturday and Sunday. ``datetime64[D]`` counts from
#: Thursday 1 January 1970, so ``(days + 4) % 7`` gives Monday = 0.
_SATURDAY: Final[int] = 5
_SUNDAY: Final[int] = 6

#: A gap of at least this many whole days, on an intraday series, is a holiday
#: rather than a broker drop.
_HOLIDAY_MINIMUM_DAYS: Final[int] = 1

#: A gap of at most this many intervals is the shape a broker feed drops.
_BROKER_MAXIMUM_INTERVALS: Final[int] = 12


class OrderingRule(BaseRule):
    """Duplicate and out-of-order timestamps.

    Both are **fatal**. A duplicate timestamp means two bars claim the same
    instant, so every lookup by time is ambiguous and every aggregate
    double-counts. An out-of-order bar means a return was computed backwards.
    Neither produces an error downstream; both produce a number that is wrong
    and looks fine, which is why they stop a dataset from being used at all.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> stamps = [datetime(2026, 8, 3, h, tzinfo=UTC) for h in (0, 1, 1, 3)]
        >>> chunk = BarChunk.from_arrays(stamps, [1.0] * 4, [1.2] * 4, [0.9] * 4, [1.1] * 4)
        >>> context = RuleContext(
        ...     chunk=chunk, statistics=SeriesStatistics(), settings=RuleSettings()
        ... )
        >>> findings = OrderingRule().check(context)
        >>> findings[0].kind, findings[0].count
        (<FindingKind.DUPLICATE_TIMESTAMP: 'duplicate_timestamp'>, 1)
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("ordering")

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for duplicate and reversed timestamps.

        Args:
            context: The window.

        Returns:
            Up to two findings.
        """
        # Nanoseconds, not seconds: this rule reads a zero gap as "the same
        # instant", and every gap in a tick series truncates to zero seconds.
        # Judged in seconds, a perfectly ordered tick file reports every bar
        # after the first as a fatal duplicate.
        gaps = context.intervals_nanoseconds()
        if gaps.size == 0:
            return []

        # The first entry is measured against the previous chunk's last bar,
        # which is zero when there is none - not a duplicate, so it is excluded.
        start = 0 if context.previous_timestamp is not None else 1
        window = gaps[start:]
        if window.size == 0:
            return []

        findings: list[Finding] = []

        duplicates = np.flatnonzero(window == 0) + start
        if duplicates.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.DUPLICATE_TIMESTAMP,
                        Severity.FATAL,
                        "two or more bars share a timestamp",
                        remedy="deduplicate, keeping the first occurrence",
                    ),
                    context,
                    duplicates,
                )
            )

        reversed_positions = np.flatnonzero(window < 0) + start
        if reversed_positions.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.OUT_OF_ORDER,
                        Severity.FATAL,
                        "bars are not in ascending time order",
                        remedy="sort chronologically",
                    ),
                    context,
                    reversed_positions,
                    detail=lambda index: {
                        "seconds_backwards": int(-gaps[index]) if index < gaps.size else 0
                    },
                )
            )

        return findings


class ContinuityRule(BaseRule):
    """Gaps in the timestamp sequence, classified by shape.

    A gap is any interval longer than the series' modal one. What matters is
    *which kind*, because a weekend is not a fault and a two-hour hole in a
    Tuesday afternoon is.

    Only runs on a series with a discoverable cadence: a tick series or one
    whose spacing is genuinely irregular has no "expected" bar, and reporting
    every interval as a gap would be noise rather than a finding.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> base = datetime(2026, 8, 3, tzinfo=UTC)
        >>> stamps = [base, base + timedelta(hours=1), base + timedelta(hours=5)]
        >>> chunk = BarChunk.from_arrays(stamps, [1.0] * 3, [1.2] * 3, [0.9] * 3, [1.1] * 3)
        >>> statistics = SeriesStatistics(bars=3, interval_seconds=3600, regularity=0.9)
        >>> context = RuleContext(chunk=chunk, statistics=statistics, settings=RuleSettings())
        >>> [f.kind.value for f in ContinuityRule().check(context)]
        ['broker_gap', 'missing_bar']
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("continuity")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the series has a cadence to measure gaps against.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` for a series with no modal interval or one too
            irregular for the notion of a missing bar to mean anything.
        """
        if not context.size:
            return False, "window is empty"
        if not context.statistics.interval_seconds:
            return False, "series has no discoverable cadence; gaps are undefined"

        minimum_regularity = 0.5
        if context.statistics.regularity < minimum_regularity:
            return False, (
                f"series is only {context.statistics.regularity:.0%} regular; "
                "too irregular for missing bars to be meaningful"
            )
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Find and classify gaps.

        Args:
            context: The window.

        Returns:
            One finding per gap kind that occurred, plus a count of the bars
            those gaps imply are missing.
        """
        interval = context.statistics.interval_seconds
        if not interval:
            return []

        gaps = context.intervals_seconds()
        start = 0 if context.previous_timestamp is not None else 1
        if gaps.size <= start:
            return []

        threshold = interval * (context.settings.max_gap_intervals + 1)
        positions = np.flatnonzero(gaps[start:] > threshold) + start
        if positions.size == 0:
            return []

        buckets: dict[FindingKind, list[int]] = {}
        for position in positions.tolist():
            kind = self._classify(context, int(position), int(gaps[position]), interval)
            buckets.setdefault(kind, []).append(int(position))

        findings = [
            self._populate(
                self._finding(*_GAP_DESCRIPTIONS[kind]),
                context,
                np.array(indices, dtype=np.intp),
                detail=lambda index: {
                    "gap_seconds": int(gaps[index]),
                    "missing_bars": max(0, int(gaps[index]) // interval - 1),
                },
            )
            for kind, indices in buckets.items()
        ]

        # Only gaps the market did *not* have by design imply a missing bar.
        # Counting a weekend as 48 missing bars would penalise every
        # Monday-to-Friday instrument for being one, which says something about
        # the instrument and nothing about the data.
        unexpected = [
            position
            for kind, indices in buckets.items()
            if not kind.is_expected_gap
            for position in indices
        ]
        missing = int(sum(max(0, int(gaps[p]) // interval - 1) for p in unexpected))
        if missing:
            absent = self._finding(
                FindingKind.MISSING_BAR,
                Severity.WARNING,
                f"{missing:,} expected bars are absent from the sequence",
                remedy="reacquire the missing periods, or accept the gaps explicitly",
            )
            self._populate(absent, context, np.array(unexpected, dtype=np.intp))
            # The occurrence sample points at the gaps; the count is bars, not
            # gaps, because that is the quantity a study cares about.
            absent.count = missing
            findings.append(absent)

        return findings

    def _classify(
        self, context: RuleContext, position: int, gap_seconds: int, interval: int
    ) -> FindingKind:
        """Decide what kind of gap this is.

        Args:
            context: The window.
            position: Row position the gap precedes.
            gap_seconds: The gap's length.
            interval: The series' modal interval.

        Returns:
            The finding kind.

        Deliberately conservative. A gap is only called a weekend or a holiday
        when the calendar arithmetic supports it; everything else is
        unexplained. A false "weekend" hides a real problem, while a false
        "unexplained" only asks someone to look - so the asymmetry is chosen
        rather than accidental.

        **Limit.** Without an exchange calendar - Module 008 - a holiday is
        identified by its shape rather than by being on a list. A half-day
        before a holiday therefore reads as a broker gap.
        """
        if gap_seconds >= _WEEKEND_MINIMUM and self._spans_weekend(context, position):
            return FindingKind.WEEKEND_GAP

        if gap_seconds >= _HOLIDAY_MINIMUM_DAYS * _DAY_SECONDS and interval < _DAY_SECONDS:
            return FindingKind.HOLIDAY_GAP

        if gap_seconds <= interval * _BROKER_MAXIMUM_INTERVALS:
            return FindingKind.BROKER_GAP

        return FindingKind.UNEXPLAINED_GAP

    @staticmethod
    def _spans_weekend(context: RuleContext, position: int) -> bool:
        """Return whether a gap covers a Saturday or Sunday.

        Args:
            context: The window.
            position: Row position the gap precedes.

        Returns:
            ``True`` when the day before the gap is a Friday or the day the gap
            ends on is a Monday, with a weekend in between.

        Computed with :mod:`numpy` date arithmetic rather than by converting to
        :class:`datetime`, because this runs once per gap and a series can have
        a thousand of them.
        """
        if position == 0:
            return False
        stamps = context.chunk.timestamps
        if position >= stamps.size:
            return False

        before = stamps[position - 1].astype("datetime64[D]").astype("int64")
        after = stamps[position].astype("datetime64[D]").astype("int64")
        # Monday is 0: the epoch fell on a Thursday.
        for day in range(int(before), int(after) + 1):
            if (day + 4) % 7 in (_SATURDAY - 1, _SUNDAY - 1):
                return True
        return False


#: Message, severity and remedy per gap kind. Held as a table so the four gap
#: findings cannot drift apart in their wording.
_GAP_DESCRIPTIONS: Final[dict[FindingKind, tuple[FindingKind, Severity, str]]] = {
    FindingKind.WEEKEND_GAP: (
        FindingKind.WEEKEND_GAP,
        Severity.INFO,
        "gaps spanning a weekend, which the market has by design",
    ),
    FindingKind.HOLIDAY_GAP: (
        FindingKind.HOLIDAY_GAP,
        Severity.INFO,
        "gaps spanning a whole non-weekend day, most likely a market holiday",
    ),
    FindingKind.BROKER_GAP: (
        FindingKind.BROKER_GAP,
        Severity.WARNING,
        "short gaps within a trading session, the shape a feed outage leaves",
    ),
    FindingKind.UNEXPLAINED_GAP: (
        FindingKind.UNEXPLAINED_GAP,
        Severity.WARNING,
        "gaps that are neither a weekend, a holiday nor a brief outage",
    ),
}


class CadenceRule(BaseRule):
    """Timestamps that do not fit the series' own cadence.

    Two checks that both concern the *shape* of the timestamp sequence rather
    than holes in it: bars that do not land on the timeframe's boundaries, and
    a series whose spacing changes partway through.

    An unaligned timestamp - a five-minute bar at 09:03 - usually means the
    source aggregated from ticks without snapping to a grid, and it makes every
    join against another series fail silently for the unaligned rows.
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("cadence")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the series has a cadence to measure against."""
        if not context.size:
            return False, "window is empty"
        interval = context.statistics.interval_seconds
        if not interval:
            return False, "series has no discoverable cadence"
        if interval >= _DAY_SECONDS:
            return False, "daily and slower bars have no intraday grid to align to"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for unaligned timestamps and a changing cadence.

        Args:
            context: The window.

        Returns:
            Up to two findings.
        """
        interval = context.statistics.interval_seconds
        if not interval:
            return []

        findings: list[Finding] = []
        seconds = context.chunk.timestamps.astype("int64") // 1_000_000_000
        unaligned = np.flatnonzero(seconds % interval != 0)
        if unaligned.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.UNALIGNED_TIMESTAMP,
                        Severity.WARNING,
                        f"timestamps do not land on the {interval}-second grid",
                        remedy="snap timestamps to the timeframe boundary, or "
                        "re-aggregate from the source ticks",
                    ),
                    context,
                    unaligned,
                    detail=lambda index: {"offset_seconds": int(seconds[index] % interval)},
                )
            )

        gaps = context.intervals_seconds()
        start = 0 if context.previous_timestamp is not None else 1
        forward = gaps[start:]
        forward = forward[forward > 0]
        minimum_for_cadence = 20
        if forward.size >= minimum_for_cadence:
            distinct = np.unique(forward)
            # More than a handful of distinct positive intervals, on a series
            # that claims a modal cadence, means the spacing changes rather
            # than that a few bars are missing.
            irregular_threshold = 8
            if distinct.size > irregular_threshold:
                irregular = self._finding(
                    FindingKind.IRREGULAR_CADENCE,
                    Severity.INFO,
                    f"{distinct.size} distinct bar intervals in this window; "
                    "the series' cadence is not stable",
                    confidence=0.7,
                    remedy="confirm the source did not change timeframe partway through",
                )
                irregular.count = int(distinct.size)
                findings.append(irregular)

        return findings


def structural_rules() -> list[BaseRule]:
    """Return the structural rules, in the order they should run.

    Returns:
        Ordering first: every later rule assumes a sorted, deduplicated series,
        and running a gap detector over duplicates counts zero-length gaps.
    """
    return [OrderingRule(), ContinuityRule(), CadenceRule()]
