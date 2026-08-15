"""The quality score.

One number, in ``[0, 100]``, summarising a report. Its purpose is narrow and
worth stating plainly: to let an autonomous run **rank and gate** datasets
without a human reading every report.

**A single number always loses information, so this one is designed to lose the
right information.**

Three properties make it usable rather than decorative:

**A fatal finding forces zero.** Not a deduction - zero. A dataset with an
inverted bar is not "87% good", it is unusable, and any scheme where enough
clean data outvotes one impossibility would eventually let one through.

**Deductions are proportional, not per-occurrence.** Ten thousand missing bars
in ten million is a 0.1% gap; ten thousand in twenty thousand is a broken
dataset. Counting occurrences would score them identically. Every deduction is
therefore computed from the *share* of bars affected.

**Expected gaps cost nothing.** A weekend in an FX series is not a defect, and
a score that punished it would rank a Monday-to-Friday instrument below one that
trades continuously - which says something about the instrument and nothing
about the data.

The score is **not** a substitute for the report. It answers "which of these
forty datasets should I look at first?"; the report answers "what is wrong with
this one?", and only the report can be acted on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.quality.findings import FindingKind, Severity

if TYPE_CHECKING:
    from aqrp.quality.findings import Finding, QualityReport

__all__ = ["QualityScore", "ScoreWeights", "score_report"]

#: The score a dataset with no findings receives.
PERFECT: Final[float] = 100.0

#: Grade boundaries. Deliberately coarse: a score of 84 and one of 86 differ by
#: less than the measurement's own uncertainty, and presenting them as different
#: grades would imply a precision the score does not have.
_GRADES: Final[tuple[tuple[float, str], ...]] = (
    (95.0, "excellent"),
    (85.0, "good"),
    (70.0, "acceptable"),
    (50.0, "poor"),
    (0.0, "unusable"),
)


@dataclass(frozen=True, slots=True)
class ScoreWeights:
    """How much each kind of problem costs.

    Each weight is the number of points deducted when **every** bar is
    affected. A weight of 40 with 5% of bars affected costs two points.

    Attributes:
        missing_bars: Bars absent from an otherwise regular series.
        unexplained_gaps: Gaps that are neither weekend, holiday nor a brief
            outage.
        broker_gaps: Short in-session outages.
        bad_ticks: Spikes that immediately reversed.
        price_spikes: Large moves that did not reverse - which are usually real,
            hence the small weight.
        range_outliers: Bars whose range dwarfs the series'.
        flat_bars: Bars with no range.
        constant_price: Runs of an unchanging close.
        stale_feed: Runs of zero volume.
        volume_anomalies: Volume spikes and isolated zero-volume bars.
        session_mismatch: Bars outside the declared session.
        dst_discontinuity: One-hour discontinuities at a clock change.
        unaligned_timestamps: Timestamps off the timeframe's grid.
        abnormal_spread: Spreads far wider than the norm.
        other: Anything not named above.

    Example:
        >>> weights = ScoreWeights()
        >>> weights.for_kind(FindingKind.MISSING_BAR) > weights.for_kind(FindingKind.FLAT_BAR)
        True
        >>> weights.for_kind(FindingKind.WEEKEND_GAP)
        0.0
    """

    missing_bars: float = 40.0
    unexplained_gaps: float = 35.0
    broker_gaps: float = 15.0
    bad_ticks: float = 50.0
    price_spikes: float = 10.0
    range_outliers: float = 10.0
    flat_bars: float = 8.0
    constant_price: float = 20.0
    stale_feed: float = 45.0
    volume_anomalies: float = 5.0
    session_mismatch: float = 25.0
    dst_discontinuity: float = 30.0
    unaligned_timestamps: float = 20.0
    abnormal_spread: float = 15.0
    other: float = 10.0

    def __post_init__(self) -> None:
        """Validate the weights.

        Raises:
            ValidationError: If any weight is negative or above 100. A negative
                weight would make a defect improve the score; one above 100
                would let a single kind drive the score below zero, which the
                clamp would hide.
        """
        for name in self.__slots__:
            value = getattr(self, name)
            if not 0.0 <= value <= PERFECT:
                message = "score weights must lie between 0 and 100"
                raise ValidationError(message, context={"weight": name, "value": value})

    def for_kind(self, kind: FindingKind) -> float:
        """Return the deduction weight for a finding kind.

        Args:
            kind: What was found.

        Returns:
            Points deducted when every bar is affected. Zero for the gaps a
            market has by design - a weekend is not a defect.
        """
        if kind in _FREE_KINDS:
            return 0.0
        return float(getattr(self, _WEIGHT_ATTRIBUTE.get(kind, "other")))


#: Which weight attribute each finding kind draws on. A name rather than a
#: lambda: the indirection is the same and the table stays inspectable, so
#: "what does a stale feed cost?" is answerable by reading it.
#:
#: A kind absent from this table falls through to `other` rather than silently
#: costing nothing, which is the failure a table of explicit zeroes would have.
_WEIGHT_ATTRIBUTE: Final[dict[FindingKind, str]] = {
    FindingKind.MISSING_BAR: "missing_bars",
    FindingKind.UNEXPLAINED_GAP: "unexplained_gaps",
    FindingKind.BROKER_GAP: "broker_gaps",
    FindingKind.IRREGULAR_CADENCE: "other",
    FindingKind.BAD_TICK: "bad_ticks",
    FindingKind.PRICE_SPIKE: "price_spikes",
    FindingKind.RANGE_OUTLIER: "range_outliers",
    FindingKind.FLAT_BAR: "flat_bars",
    FindingKind.CONSTANT_PRICE: "constant_price",
    FindingKind.STALE_FEED: "stale_feed",
    FindingKind.VOLUME_SPIKE: "volume_anomalies",
    FindingKind.ZERO_VOLUME: "volume_anomalies",
    FindingKind.SESSION_MISMATCH: "session_mismatch",
    FindingKind.DST_DISCONTINUITY: "dst_discontinuity",
    FindingKind.UNALIGNED_TIMESTAMP: "unaligned_timestamps",
    FindingKind.ABNORMAL_SPREAD: "abnormal_spread",
}

#: Kinds that cost nothing, with the reason. A mismatched *label* is not a
#: defect in the data - the bars are fine and the timeframe string is wrong -
#: and a weekend is not a defect at all. Both still appear in the report.
_FREE_KINDS: Final[frozenset[FindingKind]] = frozenset(
    {FindingKind.TIMEFRAME_MISMATCH, FindingKind.WEEKEND_GAP, FindingKind.HOLIDAY_GAP}
)


@dataclass(frozen=True, slots=True)
class QualityScore:
    """A dataset's quality, as one number and its derivation.

    Attributes:
        value: The score, in ``[0, 100]``.
        usable: Whether the data may be used at all.
        deductions: Points lost per finding kind, largest first.
        bars: Bars the score was computed over.
        reason: Why the score is what it is, in a sentence.

    Example:
        >>> score = QualityScore(value=91.5, usable=True, bars=1000)
        >>> score.grade, score.passes(85.0)
        ('good', True)
    """

    value: float
    usable: bool
    bars: int = 0
    deductions: dict[str, float] = field(default_factory=dict, compare=False)
    reason: str = ""

    def __post_init__(self) -> None:
        """Validate the score.

        Raises:
            ValidationError: If the value is outside ``[0, 100]``.
        """
        if not 0.0 <= self.value <= PERFECT:
            message = "a quality score must lie between 0 and 100"
            raise ValidationError(message, context={"value": self.value})

    @property
    def grade(self) -> str:
        """Return a coarse label for the score.

        Returns:
            One of ``excellent``, ``good``, ``acceptable``, ``poor`` or
            ``unusable``. Coarse on purpose: 84 and 86 differ by less than the
            score's own uncertainty, and separate grades would imply a
            precision it does not have.
        """
        if not self.usable:
            return "unusable"
        return next(label for threshold, label in _GRADES if self.value >= threshold)

    def passes(self, minimum: float) -> bool:
        """Return whether the score clears a threshold.

        Args:
            minimum: The threshold.

        Returns:
            ``True`` when the data is usable *and* scores at or above the
            threshold. An unusable dataset never passes, whatever the
            threshold - which is what stops a permissive gate from admitting
            one.
        """
        return self.usable and self.value >= minimum

    def describe(self) -> dict[str, Any]:
        """Return the score as a JSON-ready mapping."""
        return {
            "value": round(self.value, 2),
            "grade": self.grade,
            "usable": self.usable,
            "bars": self.bars,
            "reason": self.reason,
            "deductions": {
                kind: round(points, 3)
                for kind, points in sorted(
                    self.deductions.items(), key=lambda item: item[1], reverse=True
                )
            },
        }

    def summary(self) -> str:
        """Return a one-line human summary."""
        return f"{self.value:.1f}/100 ({self.grade}): {self.reason}"


def score_report(report: QualityReport, *, weights: ScoreWeights | None = None) -> QualityScore:
    """Reduce a quality report to one number.

    Args:
        report: What the analysis found.
        weights: How much each kind of problem costs.

    Returns:
        The score.

    Raises:
        ValidationError: If the weights are invalid.

    Example:
        >>> from aqrp.quality.findings import Finding, FindingKind, QualityReport, Severity
        >>> report = QualityReport(bars=10_000)
        >>> report.add(
        ...     Finding(FindingKind.MISSING_BAR, Severity.WARNING, "continuity", "gaps", 100)
        ... )
        >>> score = score_report(report)
        >>> score.usable, round(score.value, 1)
        (True, 99.6)
    """
    scale = weights or ScoreWeights()

    if not report.bars:
        return QualityScore(
            value=0.0,
            usable=False,
            bars=0,
            reason="the series is empty",
        )

    if not report.is_usable:
        blocking = ", ".join(sorted({finding.kind.value for finding in report.fatal}))
        return QualityScore(
            value=0.0,
            usable=False,
            bars=report.bars,
            deductions=dict.fromkeys(blocking.split(", "), PERFECT),
            reason=f"fatal findings make the data unusable: {blocking}",
        )

    deductions: dict[str, float] = {}
    for finding in report.findings:
        points = _deduction(finding, report.bars, scale)
        if points > 0:
            deductions[finding.kind.value] = deductions.get(finding.kind.value, 0.0) + points

    total = sum(deductions.values())
    value = max(0.0, PERFECT - total)

    return QualityScore(
        value=value,
        usable=True,
        bars=report.bars,
        deductions=deductions,
        reason=_reason(deductions, report),
    )


def _deduction(finding: Finding, bars: int, weights: ScoreWeights) -> float:
    """Return the points one finding costs.

    Args:
        finding: The finding.
        bars: Bars in the series.
        weights: The weights.

    Returns:
        Points to deduct.

    Proportional to the *share* of bars affected, and scaled by the rule's own
    confidence. A statistical rule that is 60% sure costs 60% of its weight,
    which is what stops a threshold judgement from dominating a score the way a
    certainty should.
    """
    weight = weights.for_kind(finding.kind)
    if weight <= 0 or not bars:
        return 0.0

    share = min(1.0, finding.count / bars)
    severity_scale = 1.0 if finding.severity is Severity.WARNING else 0.4
    return weight * share * finding.confidence * severity_scale


def _reason(deductions: dict[str, float], report: QualityReport) -> str:
    """Explain a score in a sentence.

    Args:
        deductions: Points lost per kind.
        report: The report.

    Returns:
        A sentence naming the largest contributors, or a statement that nothing
        was deducted.
    """
    if not deductions:
        findings = len(report.findings)
        if not findings:
            return "no findings"
        return f"{findings} informational finding(s), none affecting the score"

    ranked = sorted(deductions.items(), key=lambda item: item[1], reverse=True)
    named = ", ".join(f"{kind} (-{points:.1f})" for kind, points in ranked[:3])
    remainder = len(ranked) - 3
    tail = f" and {remainder} other kind(s)" if remainder > 0 else ""
    return f"mainly {named}{tail}"
