"""The rule contract.

A rule looks at a window of bars and produces findings. That is all it does: it
does not repair, it does not decide whether the data is usable, and it does not
know what any other rule found.

**Rules are stateless with respect to the data.** A rule receives a
:class:`RuleContext` carrying the window, its position in the series and the
series-level statistics computed once by the analyser. Nothing accumulates
inside a rule, which is what lets the analyser run the same rule instance over a
streamed series without the twentieth chunk seeing the first chunk's state.

**Thresholds are configuration, not constants.** A four-sigma return is
extraordinary in an equity index and ordinary in a crypto pair. Every
statistical threshold lives in :class:`RuleSettings`, and every finding a
threshold produced carries a confidence below 1.0 - because the threshold is a
judgement and the finding should say so.

**Rules are vectorised.** Each one is a handful of NumPy comparisons over the
window rather than a loop over bars, so a hundred-million-bar series costs
seconds rather than hours.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.quality.findings import MAX_OCCURRENCES, Finding, FindingKind, Occurrence, Severity

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk

__all__ = [
    "MINIMUM_MEANINGFUL_RETURN_STD",
    "QualityRule",
    "RuleContext",
    "RuleSettings",
    "SeriesStatistics",
]

#: Smallest log-return standard deviation the statistical rules will threshold
#: against. One ten-millionth is a hundredth of a basis point - two orders of
#: magnitude below the tick size of the least granular instrument this platform
#: handles. Below it a series is a straight line, and an eight-sigma test finds
#: only floating-point noise. Not configuration: it is a property of double
#: precision and of what a price can be, not a judgement about a market.
MINIMUM_MEANINGFUL_RETURN_STD: float = 1e-7


@dataclass(frozen=True, slots=True)
class RuleSettings:
    """Thresholds the statistical rules judge against.

    Attributes:
        spike_sigma: Return magnitude, in standard deviations, above which a
            move is reported as a spike. Four is roughly one bar in sixteen
            thousand for a normal distribution and far more often than that for
            real returns, which is why the finding is a warning rather than a
            fatal.
        range_sigma: Bar range, in standard deviations above the mean, at which
            a bar is an outlier.
        volume_sigma: Volume, in standard deviations, at which a bar is an
            outlier.
        bad_tick_reversion: Fraction of a spike that must be given back on the
            next bar for it to be a bad tick rather than a real move. 0.8 means
            "eighty per cent of it reversed immediately", which no genuine move
            does.
        constant_price_run: Consecutive identical closes before a run is
            reported.
        zero_volume_run: Consecutive zero-volume bars before a feed is reported
            as stale.
        spread_sigma: Spread width, in standard deviations, at which a spread is
            abnormal.
        max_gap_intervals: Gap length, in whole intervals, above which a gap is
            reported rather than treated as ordinary jitter.
        session_hours: Hours of the day the instrument trades, as
            ``(start, end)`` in UTC. Empty means the instrument trades around
            the clock and the session rule does not apply.
        min_bars_for_statistics: Bars below which the statistical rules do not
            run at all. A standard deviation from thirty bars is not a
            distribution, and thresholding against it produces confident
            nonsense.

    Example:
        >>> settings = RuleSettings(spike_sigma=6.0)
        >>> settings.spike_sigma
        6.0
    """

    spike_sigma: float = 8.0
    range_sigma: float = 8.0
    volume_sigma: float = 10.0
    bad_tick_reversion: float = 0.8
    constant_price_run: int = 10
    zero_volume_run: int = 20
    spread_sigma: float = 6.0
    max_gap_intervals: int = 1
    session_hours: tuple[int, int] | None = None
    min_bars_for_statistics: int = 100

    def __post_init__(self) -> None:
        """Validate the settings.

        Raises:
            ValidationError: If a threshold is not positive, if the reversion
                fraction is outside ``[0, 1]``, or if the session hours are not
                a valid pair.
        """
        for name in ("spike_sigma", "range_sigma", "volume_sigma", "spread_sigma"):
            value = getattr(self, name)
            if value <= 0:
                message = "sigma thresholds must be positive"
                raise ValidationError(message, context={"setting": name, "value": value})

        if not 0.0 <= self.bad_tick_reversion <= 1.0:
            message = "bad-tick reversion must be a fraction between 0 and 1"
            raise ValidationError(message, context={"bad_tick_reversion": self.bad_tick_reversion})

        if self.session_hours is not None:
            start, end = self.session_hours
            hours_in_day = 24
            if not (0 <= start < hours_in_day and 0 < end <= hours_in_day):
                message = "session hours must lie within a day"
                raise ValidationError(message, context={"session_hours": self.session_hours})


@dataclass(slots=True)
class SeriesStatistics:
    """What the analyser measured once, for every rule to threshold against.

    Computed from a sample of the series rather than per chunk. A rule that
    computed its own standard deviation per chunk would judge each chunk
    against itself, so a chunk that is *entirely* anomalous would look normal -
    which is exactly the case worth catching.

    Attributes:
        bars: Bars the statistics were computed from.
        interval_seconds: The modal spacing between bars.
        regularity: Share of intervals matching the modal one.
        return_mean: Mean log return.
        return_std: Standard deviation of log returns.
        range_mean: Mean bar range.
        range_std: Standard deviation of bar range.
        volume_mean: Mean volume.
        volume_std: Standard deviation of volume.
        price_mean: Mean close.
        zero_volume_share: Fraction of bars with no volume.

    Example:
        >>> stats = SeriesStatistics(bars=1000, return_std=0.001)
        >>> stats.has_distribution
        True
    """

    bars: int = 0
    interval_seconds: int | None = None
    regularity: float = 0.0
    return_mean: float = 0.0
    return_std: float = 0.0
    range_mean: float = 0.0
    range_std: float = 0.0
    volume_mean: float = 0.0
    volume_std: float = 0.0
    price_mean: float = 0.0
    zero_volume_share: float = 0.0

    @property
    def has_distribution(self) -> bool:
        """Return whether the return statistics can be thresholded against.

        Returns:
            ``True`` when the standard deviation is meaningfully positive. A
            constant series has a zero deviation, and dividing by it would make
            every bar infinitely anomalous.

        The floor is *absolute*, not merely non-zero. A series whose returns
        vary by a millionth of a basis point is a straight line as far as any
        market is concerned - a synthetic ramp, a stale quote republished with
        a rounding wobble - and the only thing an eight-sigma test can find in
        it is floating-point noise, reported with full confidence. One tick on
        the least granular instrument this platform handles is several orders
        of magnitude above this.
        """
        return self.return_std > MINIMUM_MEANINGFUL_RETURN_STD

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "bars": self.bars,
            "interval_seconds": self.interval_seconds,
            "regularity": round(self.regularity, 4),
            "return_std": self.return_std,
            "range_mean": self.range_mean,
            "range_std": self.range_std,
            "volume_mean": self.volume_mean,
            "volume_std": self.volume_std,
            "zero_volume_share": round(self.zero_volume_share, 4),
        }


@dataclass(frozen=True, slots=True)
class RuleContext:
    """Everything a rule is given.

    Attributes:
        chunk: The window of bars to examine.
        offset: The window's first row position within the whole series, so a
            finding's index refers to the series rather than to the chunk.
        statistics: Series-level statistics to threshold against.
        settings: The thresholds.
        previous_close: The close of the bar immediately before the window, or
            ``None`` at the start. Without it, the first bar of every chunk
            would have no return and a spike straddling a chunk boundary would
            be invisible - which is exactly where a concatenation error shows.
        previous_timestamp: The timestamp before the window, for the same
            reason applied to gaps.
        spread: A spread column when the source had one, for the spread rules.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> chunk = BarChunk.from_arrays(
        ...     [datetime(2026, 8, 3, tzinfo=UTC)], [1.0], [1.2], [0.9], [1.1], [10.0]
        ... )
        >>> context = RuleContext(
        ...     chunk=chunk, statistics=SeriesStatistics(), settings=RuleSettings()
        ... )
        >>> len(context.chunk)
        1
    """

    chunk: BarChunk
    statistics: SeriesStatistics
    settings: RuleSettings
    offset: int = 0
    previous_close: float | None = None
    previous_timestamp: datetime | None = None
    spread: NDArray[np.float64] | None = field(default=None, compare=False)

    @property
    def size(self) -> int:
        """Return how many bars are in the window."""
        return len(self.chunk)

    def timestamp_at(self, index: int) -> datetime | None:
        """Return the timestamp of one row in the window.

        Args:
            index: Row position within the window.

        Returns:
            The instant, or ``None`` when out of range.
        """
        if not 0 <= index < len(self.chunk):
            return None
        return self.chunk.slice(index, index + 1).start

    def series_index(self, index: int) -> int:
        """Return a window row's position in the whole series.

        Args:
            index: Row position within the window.

        Returns:
            The absolute position.
        """
        return self.offset + index

    def log_returns(self) -> NDArray[np.float64]:
        """Return the window's log returns, including the one from before it.

        Returns:
            One return per bar. The first is measured against
            :attr:`previous_close` where there is one and is zero otherwise, so
            the array always aligns with the bars and a caller never has to
            offset by one.

        Log rather than simple returns: a spike threshold in standard
        deviations is symmetric in log space and is not in simple space, so a
        -50% move and a +100% move should be equally anomalous and only log
        returns make them so.
        """
        closes = self.chunk.close
        if closes.size == 0:
            return np.zeros(0, dtype="float64")

        anchor = self.previous_close if self.previous_close is not None else float(closes[0])
        extended = np.concatenate([np.array([anchor], dtype="float64"), closes])
        with np.errstate(divide="ignore", invalid="ignore"):
            returns = np.diff(np.log(extended))
        # A non-positive price makes the log undefined; the OHLC rules report
        # that separately, and here it must not become a spurious spike.
        return cast("NDArray[np.float64]", np.nan_to_num(returns, nan=0.0, posinf=0.0, neginf=0.0))

    def intervals_nanoseconds(self) -> NDArray[np.int64]:
        """Return the gaps between consecutive bars, in nanoseconds.

        Returns:
            One gap per bar, at the timestamps' own resolution. The first is
            measured against :attr:`previous_timestamp` where there is one and
            is zero otherwise, so gaps straddling a chunk boundary are seen.

        This is the primitive; :meth:`intervals_seconds` rounds it. Any rule
        that treats a zero gap as *identical timestamps* - rather than as a
        short one - must use this, because a tick series has hundreds of
        distinct sub-second gaps that all round to zero seconds.
        """
        stamps = self.chunk.timestamps.astype("int64")
        if stamps.size == 0:
            return np.zeros(0, dtype="int64")

        if self.previous_timestamp is not None:
            anchor = np.datetime64(self.previous_timestamp.replace(tzinfo=None), "ns").astype(
                "int64"
            )
        else:
            anchor = stamps[0]
        extended = np.concatenate([np.array([anchor], dtype="int64"), stamps])
        return cast("NDArray[np.int64]", np.diff(extended))

    def intervals_seconds(self) -> NDArray[np.int64]:
        """Return the gaps between consecutive bars, in whole seconds.

        Returns:
            One gap per bar, truncated towards negative infinity. Sub-second
            gaps therefore read as zero, which is why equality against zero
            here means "less than a second apart" and not "the same instant".
        """
        return self.intervals_nanoseconds() // 1_000_000_000


@runtime_checkable
class QualityRule(Protocol):
    """Examines a window of bars and reports what is wrong with it."""

    @property
    def name(self) -> str:
        """Return the rule's stable name, used in reports and configuration."""
        ...

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether this rule can run against a window.

        Args:
            context: The window and its statistics.

        Returns:
            A ``(applicable, reason)`` pair. The reason is recorded when the
            rule is skipped, because "no spread problems found" and "spread was
            never checked" are different statements and only one is reassuring.
        """
        ...

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Examine a window.

        Args:
            context: The window and its statistics.

        Returns:
            Findings, empty when nothing was wrong. A rule never raises for a
            *finding*: bad data is what it exists to describe.
        """
        ...


class BaseRule(ABC):
    """Common machinery for a rule.

    Not required - a rule satisfies :class:`QualityRule` structurally - but
    every rule here uses it, because the alternative is thirty copies of the
    same finding-construction code drifting apart in their messages.

    Args:
        name: The rule's stable name.
    """

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        """Initialise the rule."""
        self._name = name

    @property
    def name(self) -> str:
        """Return the rule's stable name."""
        return self._name

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether the rule can run.

        Args:
            context: The window.

        Returns:
            ``(True, "")`` by default; a rule with a prerequisite overrides it.
        """
        return bool(context.size), "" if context.size else "window is empty"

    @abstractmethod
    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Examine a window.

        Args:
            context: The window and its statistics.

        Returns:
            Findings, empty when nothing was wrong. A rule never raises for a
            *finding*: bad data is what it exists to describe.

        Abstract so that a subclass that forgets to implement it fails at
        import rather than being silently skipped by the analyser.
        """

    def _finding(
        self,
        kind: FindingKind,
        severity: Severity,
        message: str,
        *,
        confidence: float = 1.0,
        remedy: str = "",
    ) -> Finding:
        """Build an empty finding attributed to this rule.

        Args:
            kind: What was found.
            severity: How much it matters.
            message: A sentence a person can act on.
            confidence: How sure the rule is.
            remedy: What would fix it.

        Returns:
            A finding with a zero count, to be populated by
            :meth:`~aqrp.quality.findings.Finding.add`.
        """
        return Finding(
            kind=kind,
            severity=severity,
            rule=self._name,
            message=message,
            confidence=confidence,
            remedy=remedy,
        )

    @staticmethod
    def _populate(
        finding: Finding,
        context: RuleContext,
        positions: NDArray[np.intp],
        detail: Any = None,
    ) -> Finding:
        """Fill a finding from the positions a vectorised check flagged.

        Args:
            finding: The finding to populate.
            context: The window.
            positions: Row positions within the window that failed.
            detail: Optional callable taking a position and returning a
                mapping of what was observed there.

        Returns:
            The finding, with its count set and a bounded sample attached.

        The count is set in bulk rather than by calling ``add`` per position:
        a rule that fired on ten million bars would otherwise spend ten million
        Python calls building a sample it caps at twenty.
        """
        count = int(positions.size)
        if not count:
            return finding

        finding.count = count
        for position in positions[:MAX_OCCURRENCES].tolist():
            index = int(position)
            finding.occurrences.append(
                Occurrence(
                    index=context.series_index(index),
                    timestamp=context.timestamp_at(index),
                    detail=detail(index) if detail is not None else {},
                )
            )
        return finding
