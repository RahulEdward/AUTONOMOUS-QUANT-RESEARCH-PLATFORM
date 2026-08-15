"""Data cleaning and quality assessment.

Answers the question :mod:`aqrp.data` does not: the loader decides whether a
*row* can become a bar; this decides whether the resulting *series* is sound.

Three stages, deliberately separate::

    from aqrp.quality import QualityAnalyzer, CleaningPipeline, score_report

    report = QualityAnalyzer().analyse(chunks)  # what is wrong
    score = score_report(report)  # how bad, as one number

    pipeline = CleaningPipeline()
    cleaned = list(pipeline.clean(chunks))  # what to do about it
    audit = pipeline.report.audit  # what was actually done

**Analysis and cleaning are separate on purpose.** A dataset's *problems* and
the *corrections applied to them* are two lists a reviewer can compare. Merged,
they become one list of things that silently happened, and six months later
nobody can say whether a result came from the vendor's numbers or from a repair.

**Three severities, and the distinction is the point.** ``FATAL`` means the data
is wrong and cannot be used - an inverted bar, a duplicate timestamp. ``WARNING``
means it is usable and something will change results. ``INFO`` means it is worth
recording and not worth acting on. A single "issue count" would make ten
thousand weekend gaps and one impossible bar look alike.

**Nothing is modified silently.** Every correction is recorded in an
:class:`~aqrp.quality.cleaning.AuditLog` with what it changed and why. A repair
that *invents* data - interpolating a bad tick - is off by default, capped, and
flagged, because a backtest over invented bars measures the interpolation as
much as the strategy.

**Statistical findings are judgements and say so.** Every threshold is
configuration, every such finding carries a confidence below 1.0, and none is
fatal. A twelve-sigma return is extraordinary and it is also what an index does
when a war starts.

**What this module deliberately cannot do.** Repairing a daylight-saving
discontinuity, a session mismatch or a holiday gap needs exchange calendars,
which :mod:`aqrp.sessions` owns. All three are *detected* here and none is
corrected: a guess
would produce a series that is wrong in a way nothing downstream could detect.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration and observability. It consumes
    :class:`~aqrp.domain.chunks.BarChunk` values and knows nothing about where
    they came from, so a series read from a CSV, a database or a plugin is
    judged identically.

Submodules:
    analysis: Runs the rules and collects findings.
    cleaning: Applies repairs and records every one.
    findings: The vocabulary - severities, kinds, reports.
    rules: The four rule families.
    scoring: Reduces a report to one number for ranking and gating.
"""

from __future__ import annotations

from aqrp.quality.analysis import QualityAnalyzer, analyse, measure_series
from aqrp.quality.cleaning import (
    AuditLog,
    CleaningOptions,
    CleaningPipeline,
    CleaningReport,
    Correction,
    CorrectionKind,
    clean,
)
from aqrp.quality.findings import Finding, FindingKind, QualityReport, Severity
from aqrp.quality.rules import (
    QualityRule,
    RuleContext,
    RuleSettings,
    SeriesStatistics,
    all_rules,
)
from aqrp.quality.scoring import QualityScore, ScoreWeights, score_report

__all__ = [
    "AuditLog",
    "CleaningOptions",
    "CleaningPipeline",
    "CleaningReport",
    "Correction",
    "CorrectionKind",
    "Finding",
    "FindingKind",
    "QualityAnalyzer",
    "QualityReport",
    "QualityRule",
    "QualityScore",
    "RuleContext",
    "RuleSettings",
    "ScoreWeights",
    "SeriesStatistics",
    "Severity",
    "all_rules",
    "analyse",
    "clean",
    "measure_series",
    "score_report",
]
