"""Calendar and timezone rules.

Three questions about *when* the bars are, rather than what they contain: does
the series trade at the hours the instrument should, does its timestamp
sequence show a daylight-saving discontinuity, and does its observed cadence
match the timeframe it claims.

**The honest limit, stated once and repeated in each rule.** The platform has no
exchange calendars until Module 008. These rules therefore work from *shape*
rather than from a list of venues and holidays: a session is a range of hours a
caller supplies, a DST transition is a one-hour discontinuity at a plausible
boundary, and a timeframe mismatch is the observed modal interval disagreeing
with the declared one.

That makes them **detectors, not adjudicators**. Each reports at a confidence
below 1.0, and none is fatal. A DST discontinuity found here is a finding for a
human to resolve with the calendar module, not something this code should
attempt to correct - shifting an hour of bars on a guess produces a series that
is wrong in a way nothing downstream can detect.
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

__all__ = ["DaylightSavingRule", "SessionRule", "TimeframeRule", "calendar_rules"]

_HOUR_SECONDS: Final[int] = 3_600
_DAY_SECONDS: Final[int] = 86_400

#: A gap or overlap within this tolerance of an hour is a DST candidate.
_DST_TOLERANCE: Final[int] = 60

#: Months a northern-hemisphere DST transition falls in. Used only to raise the
#: rule's confidence, never to suppress a finding outside them: the southern
#: hemisphere transitions in the opposite months, and a series can carry either.
_TRANSITION_MONTHS: Final[frozenset[int]] = frozenset({3, 4, 9, 10, 11})


class SessionRule(BaseRule):
    """Bars outside the hours the instrument should trade.

    Only runs when a caller declared the session hours: without them, "outside
    the session" has no meaning, and guessing at a venue's hours from the data
    would make the rule agree with whatever it was given.

    A finding here usually means one of two things, and the report says so
    rather than picking: the source's timezone was misread - so every bar is
    shifted by a fixed offset - or the export genuinely includes an extended
    session the study did not expect.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> stamps = [datetime(2026, 8, 3, h, tzinfo=UTC) for h in (8, 12, 22)]
        >>> chunk = BarChunk.from_arrays(stamps, [1.0] * 3, [1.2] * 3, [0.9] * 3, [1.1] * 3)
        >>> settings = RuleSettings(session_hours=(7, 16))
        >>> context = RuleContext(chunk=chunk, statistics=SeriesStatistics(), settings=settings)
        >>> [(f.kind.value, f.count) for f in SessionRule().check(context)]
        [('session_mismatch', 1)]
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("session")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether session hours were declared.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` when no session was declared. Recorded rather
            than passed silently: "no session problems" and "the session was
            never checked" are different statements.
        """
        if not context.size:
            return False, "window is empty"
        if context.settings.session_hours is None:
            return False, "no trading session was declared for this instrument"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for bars outside the declared session.

        Args:
            context: The window.

        Returns:
            At most one finding.
        """
        session = context.settings.session_hours
        if session is None:
            return []

        start, end = session
        hours = (context.chunk.timestamps.astype("int64") // 1_000_000_000 % _DAY_SECONDS) // 3600

        # A session that wraps midnight - a 22:00 to 06:00 Asian session - is
        # the union of two ranges rather than one, and treating it as one range
        # would flag the entire session as outside itself.
        outside = (
            (hours < start) | (hours >= end) if start < end else (hours < start) & (hours >= end)
        )

        positions = np.flatnonzero(outside)
        if positions.size == 0:
            return []

        share = positions.size / len(context.chunk)
        return [
            self._populate(
                self._finding(
                    FindingKind.SESSION_MISMATCH,
                    Severity.WARNING,
                    f"{share:.1%} of bars fall outside the declared "
                    f"{start:02d}:00-{end:02d}:00 UTC session",
                    confidence=0.7,
                    remedy="a uniform offset points at a misread source timezone; "
                    "a scattering points at an extended session in the export",
                ),
                context,
                positions,
                detail=lambda index: {"hour_utc": int(hours[index])},
            )
        ]


class DaylightSavingRule(BaseRule):
    """One-hour discontinuities where a clock change would put one.

    A series stored in a local timezone and converted to UTC without the
    transition rules shows an hour that repeats in autumn and an hour that
    vanishes in spring. Both look like ordinary data: the autumn one is a run of
    duplicate-ish timestamps and the spring one is a gap, and neither is
    obviously wrong.

    The rule looks for a gap or overlap of very close to one hour, on an
    intraday series, and reports it. Its confidence is higher when the
    discontinuity falls in a month a transition is plausible in.

    **It does not repair.** Shifting an hour of bars requires knowing the
    source's actual zone and its transition rules - Module 008's calendars. A
    guess would produce a series that is wrong in a way nothing downstream can
    detect, which is worse than a series that is wrong and flagged.
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("daylight_saving")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the series is intraday enough for an hour to show.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` for daily or slower bars, where a one-hour
            discontinuity cannot appear.
        """
        if not context.size:
            return False, "window is empty"
        interval = context.statistics.interval_seconds
        if not interval:
            return False, "series has no discoverable cadence"
        if interval >= _HOUR_SECONDS:
            # At an hourly cadence or slower, a one-hour discontinuity is
            # exactly one missing bar, and nothing in the timestamps can
            # separate the two. Claiming to would produce a false DST finding
            # on every feed outage.
            return False, (
                "bars are an hour or longer; a clock change is indistinguishable "
                "from a single missing bar"
            )
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for one-hour discontinuities.

        Args:
            context: The window.

        Returns:
            At most one finding.
        """
        interval = context.statistics.interval_seconds
        if not interval:
            return []

        gaps = context.intervals_seconds()
        start = 0 if context.previous_timestamp is not None else 1
        if gaps.size <= start:
            return []

        window = gaps[start:]
        # A spring-forward leaves a gap of one hour *more* than expected; an
        # autumn fall-back leaves one hour *less*, which on a series without
        # duplicates shows as a repeated stretch rather than a negative gap.
        excess = window - interval
        candidates = np.flatnonzero(np.abs(np.abs(excess) - _HOUR_SECONDS) <= _DST_TOLERANCE)
        if candidates.size == 0:
            return []

        positions = candidates + start
        months = (context.chunk.timestamps.astype("datetime64[M]").astype("int64") % 12) + 1
        plausible = sum(
            1 for position in positions.tolist() if int(months[position]) in _TRANSITION_MONTHS
        )
        confidence = 0.8 if plausible == positions.size else 0.5

        return [
            self._populate(
                self._finding(
                    FindingKind.DST_DISCONTINUITY,
                    Severity.WARNING,
                    "one-hour discontinuities consistent with a daylight-saving "
                    "transition applied to the source but not to its timezone",
                    confidence=confidence,
                    remedy="confirm the source's timezone; the platform cannot repair "
                    "this without exchange calendars, and guessing would produce a "
                    "shift nothing downstream could detect",
                ),
                context,
                positions,
                detail=lambda index: {
                    "gap_seconds": int(gaps[index]),
                    "expected_seconds": interval,
                    "month": int(months[index]),
                },
            )
        ]


class TimeframeRule(BaseRule):
    """The observed cadence against the declared timeframe.

    A file called ``EURUSD_M5.csv`` whose bars are five *minutes* apart is
    consistent; one whose bars are one minute apart is not, and every statistic
    computed from it under the wrong assumption is scaled wrongly - an
    annualised volatility out by a factor of the square root of five.

    Informational rather than a warning: the *data* is fine, the *label* is
    wrong, and the fix is to correct the label rather than the bars.
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("timeframe")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether there is a cadence and a claim to compare.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` when either is missing.
        """
        if not context.size:
            return False, "window is empty"
        if not context.statistics.interval_seconds:
            return False, "series has no discoverable cadence"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:  # noqa: ARG002 - protocol signature
        """Compare the observed cadence with the declared timeframe.

        Args:
            context: The window.

        Returns:
            Empty. The comparison needs the declared timeframe, which the
            analyser holds rather than the rule - see
            :meth:`compare`, which the analyser calls once per series rather
            than once per chunk. A per-chunk check would report the same
            mismatch fifteen hundred times.
        """
        return []

    def compare(self, observed_seconds: int, declared_seconds: int) -> Finding | None:
        """Report a disagreement between observed and declared cadence.

        Args:
            observed_seconds: The modal interval measured from the data.
            declared_seconds: The interval the timeframe label implies.

        Returns:
            A finding with a count of one, or ``None`` when they agree.

        One, not one per bar: this is a single fact about the series, and a
        count of ten million would dominate every summary while saying nothing
        more than a count of one does.
        """
        if not declared_seconds or observed_seconds == declared_seconds:
            return None

        finding = self._finding(
            FindingKind.TIMEFRAME_MISMATCH,
            Severity.INFO,
            f"bars are {observed_seconds}s apart but the source is labelled as {declared_seconds}s",
            confidence=0.9,
            remedy="correct the declared timeframe; every annualised statistic scales with it",
        )
        finding.count = 1
        return finding


def calendar_rules() -> list[BaseRule]:
    """Return the calendar and timezone rules.

    Returns:
        The rules. All are detectors: none repairs, because repairing any of
        them correctly needs the exchange calendars Module 008 owns.
    """
    return [SessionRule(), DaylightSavingRule(), TimeframeRule()]
