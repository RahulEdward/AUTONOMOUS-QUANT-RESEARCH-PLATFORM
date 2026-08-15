"""Findings: what a quality check discovered.

The vocabulary the whole engine speaks. A rule produces :class:`Finding`
objects; an analysis collects them into a :class:`QualityReport`; a score
summarises the report into one number a decision can be made from.

**Three severities, and the distinction is the point.**

``FATAL``
    The data is *wrong*, not merely imperfect. A high below a low, a duplicate
    timestamp, a bar from the future. Nothing downstream can produce a correct
    result from it, so a dataset with a fatal finding must not be used until it
    is repaired.

``WARNING``
    The data is usable but something is off in a way that will change results:
    a gap where a session should be continuous, a price spike of forty standard
    deviations, a run of identical closes. A study can proceed and must record
    that it did.

``INFO``
    An observation worth keeping and not worth acting on: a weekend gap in an
    FX series, a low-volume holiday session, a timeframe that differs from what
    the file name claimed.

The distinction exists because a single "issue count" is useless. Ten thousand
weekend gaps and one inverted bar are both "10,001 issues", and only one of them
means the dataset cannot be used.

**Findings are evidence, never actions.** A finding says what was observed,
where, and how confident the rule is. Whether to repair it is
:mod:`aqrp.quality.cleaning`'s decision, taken separately and recorded
separately - so that a dataset's problems and the corrections applied to them
are two lists a reviewer can compare.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from datetime import datetime

__all__ = [
    "Finding",
    "FindingKind",
    "QualityReport",
    "Severity",
]

#: Occurrences retained per finding kind. Enough to see the pattern; a corrupt
#: file must not produce a report larger than the data it describes.
MAX_OCCURRENCES: Final[int] = 20


class Severity(enum.StrEnum):
    """How much a finding matters.

    Ordered, so a report can be filtered by "at least this bad" without a
    lookup table.
    """

    INFO = "info"
    WARNING = "warning"
    FATAL = "fatal"

    @property
    def rank(self) -> int:
        """Return the severity's position in the order, lowest first."""
        return _SEVERITY_ORDER[self]

    def __lt__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is less serious than another."""
        return self.rank < other.rank

    def __le__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is no more serious than another."""
        return self.rank <= other.rank

    def __gt__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is more serious than another."""
        return self.rank > other.rank

    def __ge__(self, other: Severity) -> bool:  # type: ignore[override]
        """Return whether this severity is at least as serious as another."""
        return self.rank >= other.rank


_SEVERITY_ORDER: Final[dict[Severity, int]] = {
    Severity.INFO: 0,
    Severity.WARNING: 1,
    Severity.FATAL: 2,
}


class FindingKind(enum.StrEnum):
    """What was found.

    A closed vocabulary. The *distribution* of kinds is the diagnosis, in the
    same way the rejection kinds are for the loader: ten thousand
    ``MISSING_BAR`` findings mean a different thing from ten thousand
    ``PRICE_SPIKE``, and a single "issue" count would leave both looking alike.
    """

    # -- structure -------------------------------------------------------------
    #: Two or more bars share a timestamp.
    DUPLICATE_TIMESTAMP = "duplicate_timestamp"
    #: A bar's timestamp is earlier than its predecessor's.
    OUT_OF_ORDER = "out_of_order"
    #: An expected bar is absent from an otherwise regular series.
    MISSING_BAR = "missing_bar"
    #: A gap longer than one interval that is not a weekend or a holiday.
    UNEXPLAINED_GAP = "unexplained_gap"
    #: A gap spanning a weekend, which FX and equity series have by design.
    WEEKEND_GAP = "weekend_gap"
    #: A gap spanning a full non-weekend day - a market holiday.
    HOLIDAY_GAP = "holiday_gap"
    #: A short gap of a few intervals, the shape a broker feed drops.
    BROKER_GAP = "broker_gap"
    #: The series' timestamp spacing changes partway through.
    IRREGULAR_CADENCE = "irregular_cadence"

    # -- OHLC integrity --------------------------------------------------------
    #: ``high < low``.
    INVERTED_RANGE = "inverted_range"
    #: The open lies outside ``[low, high]``.
    OPEN_OUT_OF_RANGE = "open_out_of_range"
    #: The close lies outside ``[low, high]``.
    CLOSE_OUT_OF_RANGE = "close_out_of_range"
    #: A price at or below zero.
    NON_POSITIVE_PRICE = "non_positive_price"
    #: A negative bid-ask spread.
    NEGATIVE_SPREAD = "negative_spread"
    #: A spread far wider than the series' norm.
    ABNORMAL_SPREAD = "abnormal_spread"
    #: ``open == high == low == close``: a bar with no range at all.
    FLAT_BAR = "flat_bar"
    #: A run of bars with an identical close.
    CONSTANT_PRICE = "constant_price"

    # -- anomalies -------------------------------------------------------------
    #: A return far outside the series' own distribution.
    PRICE_SPIKE = "price_spike"
    #: A single bar whose price returns to trend immediately - a bad tick.
    BAD_TICK = "bad_tick"
    #: A bar whose range dwarfs its neighbours'.
    RANGE_OUTLIER = "range_outlier"
    #: A volume far outside the series' own distribution.
    VOLUME_SPIKE = "volume_spike"
    #: A bar with zero volume where the series normally has some.
    ZERO_VOLUME = "zero_volume"
    #: A long run of zero-volume bars - a stale or padded feed.
    STALE_FEED = "stale_feed"

    # -- calendar and time -----------------------------------------------------
    #: Bars at times the instrument's session should not cover.
    SESSION_MISMATCH = "session_mismatch"
    #: A one-hour discontinuity at a daylight-saving boundary.
    DST_DISCONTINUITY = "dst_discontinuity"
    #: Timestamps that do not land on the timeframe's boundaries.
    UNALIGNED_TIMESTAMP = "unaligned_timestamp"
    #: The observed cadence disagrees with the declared timeframe.
    TIMEFRAME_MISMATCH = "timeframe_mismatch"

    @property
    def is_structural(self) -> bool:
        """Return whether this kind concerns the sequence rather than a bar."""
        return self in _STRUCTURAL_KINDS

    @property
    def is_expected_gap(self) -> bool:
        """Return whether this kind describes a gap markets have by design."""
        return self in (FindingKind.WEEKEND_GAP, FindingKind.HOLIDAY_GAP)


_STRUCTURAL_KINDS: Final[frozenset[FindingKind]] = frozenset(
    {
        FindingKind.DUPLICATE_TIMESTAMP,
        FindingKind.OUT_OF_ORDER,
        FindingKind.MISSING_BAR,
        FindingKind.UNEXPLAINED_GAP,
        FindingKind.WEEKEND_GAP,
        FindingKind.HOLIDAY_GAP,
        FindingKind.BROKER_GAP,
        FindingKind.IRREGULAR_CADENCE,
    }
)


@dataclass(frozen=True, slots=True)
class Occurrence:
    """One instance of a finding.

    Attributes:
        index: Row position in the series.
        timestamp: When it occurred.
        detail: What was observed, in numbers.
    """

    index: int
    timestamp: datetime | None = None
    detail: dict[str, Any] = field(default_factory=dict, compare=False)

    def describe(self) -> dict[str, Any]:
        """Return the occurrence as a JSON-ready mapping."""
        return {
            "index": self.index,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            **self.detail,
        }


@dataclass(slots=True)
class Finding:
    """What one rule found, across a whole series.

    A finding is *aggregated*: one entry per kind, carrying a count and a
    bounded sample of occurrences. A finding per affected bar would produce a
    report with ten million entries for a series with a stale feed, which is
    the same as producing no report at all.

    Attributes:
        kind: What was found.
        severity: How much it matters.
        rule: Which rule produced it.
        message: A sentence a person can act on.
        count: How many bars or intervals were affected.
        occurrences: Up to :data:`MAX_OCCURRENCES` examples.
        confidence: How sure the rule is, in ``[0, 1]``. Below 1.0 for the
            statistical rules, whose thresholds are judgements rather than
            facts - a four-sigma return is unusual, not impossible.
        remedy: What would fix it, when anything would.

    Example:
        >>> finding = Finding(
        ...     kind=FindingKind.MISSING_BAR,
        ...     severity=Severity.WARNING,
        ...     rule="continuity",
        ...     message="14 expected bars are absent",
        ...     count=14,
        ... )
        >>> finding.is_blocking
        False
        >>> finding.summary()
        '[warning] missing_bar: 14 expected bars are absent (14 occurrence(s))'
    """

    kind: FindingKind
    severity: Severity
    rule: str
    message: str
    count: int = 0
    occurrences: list[Occurrence] = field(default_factory=list)
    confidence: float = 1.0
    remedy: str = ""

    def __post_init__(self) -> None:
        """Validate the finding.

        Raises:
            ValidationError: If the confidence is outside ``[0, 1]`` or the
                count is negative.
        """
        if not 0.0 <= self.confidence <= 1.0:
            message = "finding confidence must be a fraction between 0 and 1"
            raise ValidationError(message, context={"confidence": self.confidence})
        if self.count < 0:
            message = "finding count cannot be negative"
            raise ValidationError(message, context={"count": self.count})

    @property
    def is_blocking(self) -> bool:
        """Return whether this finding means the data must not be used.

        Returns:
            ``True`` for a fatal finding. The predicate a caller gates on,
            rather than comparing severities at every call site.
        """
        return self.severity is Severity.FATAL

    def add(self, index: int, timestamp: datetime | None = None, **detail: Any) -> None:
        """Record one more instance.

        Args:
            index: Row position.
            timestamp: When it occurred.
            **detail: What was observed.

        The count always increments; the sample is bounded. A rule that fired
        ten million times reports ten million and shows twenty.
        """
        self.count += 1
        if len(self.occurrences) < MAX_OCCURRENCES:
            self.occurrences.append(Occurrence(index=index, timestamp=timestamp, detail=detail))

    def describe(self) -> dict[str, Any]:
        """Return the finding as a JSON-ready mapping."""
        return {
            "kind": self.kind.value,
            "severity": self.severity.value,
            "rule": self.rule,
            "message": self.message,
            "count": self.count,
            "confidence": round(self.confidence, 3),
            "remedy": self.remedy,
            "occurrences": [occurrence.describe() for occurrence in self.occurrences],
            "occurrences_truncated": self.count > len(self.occurrences),
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        return (
            f"[{self.severity.value}] {self.kind.value}: {self.message} "
            f"({self.count} occurrence(s))"
        )


@dataclass(slots=True)
class QualityReport:
    """Everything the quality engine found about one series.

    Attributes:
        findings: One entry per kind found, most severe first.
        bars: How many bars were examined.
        start: First bar's timestamp.
        end: Last bar's timestamp.
        timeframe_seconds: The cadence the analysis worked to.
        seconds: Wall time the analysis took.
        rules_run: Names of the rules that ran.
        skipped: Rules that could not run, with the reason - a rule that needs
            a spread column and did not find one, for instance. Recorded rather
            than omitted, because "no spread problems" and "spread was never
            checked" are different statements and only one is reassuring.

    Example:
        >>> report = QualityReport(bars=1000)
        >>> report.add(Finding(FindingKind.FLAT_BAR, Severity.INFO, "ohlc", "3 flat bars", 3))
        >>> report.is_usable, report.count_at(Severity.INFO)
        (True, 3)
    """

    findings: list[Finding] = field(default_factory=list)
    bars: int = 0
    start: datetime | None = None
    end: datetime | None = None
    timeframe_seconds: int | None = None
    seconds: float = 0.0
    rules_run: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)

    def __iter__(self) -> Iterator[Finding]:
        """Iterate over the findings, most severe first."""
        return iter(self.sorted_findings())

    def __len__(self) -> int:
        """Return how many distinct findings were made."""
        return len(self.findings)

    @property
    def is_usable(self) -> bool:
        """Return whether the data may be used at all.

        Returns:
            ``False`` when any fatal finding was made. The single predicate a
            study gates on: a dataset with an inverted bar or a duplicate
            timestamp cannot produce a correct result, and proceeding produces
            a number that looks fine.
        """
        return not self.fatal

    @property
    def is_clean(self) -> bool:
        """Return whether nothing above informational was found."""
        return not any(finding.severity >= Severity.WARNING for finding in self.findings)

    @property
    def fatal(self) -> list[Finding]:
        """Return the fatal findings."""
        return [finding for finding in self.findings if finding.severity is Severity.FATAL]

    @property
    def warnings(self) -> list[Finding]:
        """Return the warnings."""
        return [finding for finding in self.findings if finding.severity is Severity.WARNING]

    @property
    def informational(self) -> list[Finding]:
        """Return the informational findings."""
        return [finding for finding in self.findings if finding.severity is Severity.INFO]

    @property
    def affected_bars(self) -> int:
        """Return the total occurrence count across every finding.

        Returns:
            A sum, not a distinct count: one bar can trigger several rules, and
            de-duplicating would need every occurrence retained, which is the
            memory the bounded sample exists to avoid.
        """
        return sum(finding.count for finding in self.findings)

    def add(self, finding: Finding) -> None:
        """Record a finding, if it fired at all.

        Args:
            finding: The finding.

        A finding with a zero count is discarded: a rule that ran and found
        nothing belongs in :attr:`rules_run`, not in the findings list, or
        every report would carry thirty entries saying "nothing here".
        """
        if finding.count:
            self.findings.append(finding)

    def extend(self, findings: Iterable[Finding]) -> None:
        """Record several findings.

        Args:
            findings: The findings.
        """
        for finding in findings:
            self.add(finding)

    def of_kind(self, kind: FindingKind) -> Finding | None:
        """Return the finding of one kind, if it was made.

        Args:
            kind: What to look for.

        Returns:
            The finding, or ``None``.
        """
        return next((finding for finding in self.findings if finding.kind is kind), None)

    def count_at(self, severity: Severity) -> int:
        """Return the total occurrences at one severity.

        Args:
            severity: Which level.

        Returns:
            The sum of counts.
        """
        return sum(f.count for f in self.findings if f.severity is severity)

    def sorted_findings(self) -> list[Finding]:
        """Return the findings, most serious and most frequent first.

        Returns:
            The findings in reading order - which is the order an operator
            should address them in.
        """
        return sorted(self.findings, key=lambda finding: (-finding.severity.rank, -finding.count))

    def merge(self, other: QualityReport) -> None:
        """Fold another report into this one.

        Args:
            other: The report to absorb - typically one chunk's findings.

        Findings of the same kind and rule are combined: their counts add and
        their samples merge up to the cap. Without that, a streamed analysis
        would report the same kind once per chunk.
        """
        self.bars += other.bars
        self.seconds += other.seconds
        if other.start and (self.start is None or other.start < self.start):
            self.start = other.start
        if other.end and (self.end is None or other.end > self.end):
            self.end = other.end
        if self.timeframe_seconds is None:
            self.timeframe_seconds = other.timeframe_seconds
        for name in other.rules_run:
            if name not in self.rules_run:
                self.rules_run.append(name)
        self.skipped.update(other.skipped)

        existing = {(finding.kind, finding.rule): finding for finding in self.findings}
        for finding in other.findings:
            match = existing.get((finding.kind, finding.rule))
            if match is None:
                self.findings.append(finding)
                existing[finding.kind, finding.rule] = finding
                continue
            match.count += finding.count
            room = MAX_OCCURRENCES - len(match.occurrences)
            if room > 0:
                match.occurrences.extend(finding.occurrences[:room])

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping."""
        return {
            "bars": self.bars,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "timeframe_seconds": self.timeframe_seconds,
            "seconds": round(self.seconds, 3),
            "usable": self.is_usable,
            "clean": self.is_clean,
            "counts": {
                "fatal": self.count_at(Severity.FATAL),
                "warning": self.count_at(Severity.WARNING),
                "info": self.count_at(Severity.INFO),
            },
            "rules_run": list(self.rules_run),
            "skipped": dict(self.skipped),
            "findings": [finding.describe() for finding in self.sorted_findings()],
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        if not self.findings:
            return f"{self.bars:,} bars: no findings"
        parts = [f"{self.bars:,} bars"]
        for severity in (Severity.FATAL, Severity.WARNING, Severity.INFO):
            count = self.count_at(severity)
            if count:
                parts.append(f"{count:,} {severity.value}")
        if not self.is_usable:
            parts.append("NOT USABLE")
        return ", ".join(parts)

    def lines(self) -> list[str]:
        """Return one line per finding, for a terminal.

        Returns:
            Findings in reading order.
        """
        return [finding.summary() for finding in self.sorted_findings()]


def worst_severity(findings: Sequence[Finding]) -> Severity | None:
    """Return the most serious severity among findings.

    Args:
        findings: The findings.

    Returns:
        The maximum, or ``None`` when there are none.
    """
    if not findings:
        return None
    return max((finding.severity for finding in findings), key=lambda severity: severity.rank)
