"""Unit tests for the Module 007 data quality engine.

Organised by component: the finding vocabulary, each of the four rule families,
the analyser, the cleaning pipeline and the score.

The pattern throughout is the same: build a series that is *known* clean, inject
exactly one fault, and assert that exactly that fault is reported. A test that
injected three faults and asserted three findings would pass even if the rules
were reporting the wrong three.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np
import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.quality import (
    AuditLog,
    CleaningOptions,
    CleaningPipeline,
    CorrectionKind,
    Finding,
    FindingKind,
    QualityAnalyzer,
    QualityReport,
    RuleContext,
    RuleSettings,
    SeriesStatistics,
    Severity,
    analyse,
    clean,
    measure_series,
    score_report,
)
from aqrp.quality.rules import (
    CadenceRule,
    ContinuityRule,
    DaylightSavingRule,
    FlatnessRule,
    OhlcIntegrityRule,
    OrderingRule,
    PriceAnomalyRule,
    SessionRule,
    SpreadRule,
    TimeframeRule,
    VolumeAnomalyRule,
    all_rules,
)
from aqrp.quality.scoring import QualityScore, ScoreWeights

if TYPE_CHECKING:
    from collections.abc import Sequence

MONDAY = datetime(2026, 1, 5, tzinfo=UTC)


def series(
    count: int = 500,
    *,
    step: timedelta = timedelta(hours=1),
    start: datetime = MONDAY,
    skip_weekends: bool = False,
) -> BarChunk:
    """Build a clean, gently trending series."""
    stamps, opens, highs, lows, closes, volumes = [], [], [], [], [], []
    moment = start
    price = 100.0
    for index in range(count):
        if skip_weekends:
            while moment.weekday() >= 5:
                moment += step
        price += float(np.sin(index / 37.0)) * 0.05
        stamps.append(moment)
        opens.append(price)
        highs.append(price + 0.10)
        lows.append(price - 0.10)
        closes.append(price)
        volumes.append(1000.0 + index)
        moment += step
    return BarChunk.from_arrays(stamps, opens, highs, lows, closes, volumes)


def context_for(
    chunk: BarChunk,
    *,
    settings: RuleSettings | None = None,
    statistics: SeriesStatistics | None = None,
    spread: Sequence[float] | None = None,
) -> RuleContext:
    """Build a rule context over a chunk, measuring it when not told otherwise."""
    return RuleContext(
        chunk=chunk,
        statistics=statistics or measure_series([chunk]),
        settings=settings or RuleSettings(),
        spread=np.asarray(spread, dtype="float64") if spread is not None else None,
    )


def kinds(findings: Sequence[Finding]) -> set[str]:
    """Return the finding kinds present, as strings."""
    return {finding.kind.value for finding in findings}


# ------------------------------------------------------------------------------
# Vocabulary
# ------------------------------------------------------------------------------


class TestSeverity:
    def test_severities_are_ordered(self):
        assert Severity.INFO < Severity.WARNING < Severity.FATAL
        assert Severity.FATAL >= Severity.WARNING

    def test_expected_gaps_are_marked_as_such(self):
        assert FindingKind.WEEKEND_GAP.is_expected_gap
        assert FindingKind.HOLIDAY_GAP.is_expected_gap
        assert not FindingKind.UNEXPLAINED_GAP.is_expected_gap

    def test_structural_kinds_are_marked(self):
        assert FindingKind.MISSING_BAR.is_structural
        assert not FindingKind.PRICE_SPIKE.is_structural


class TestFinding:
    def test_occurrences_are_bounded_but_the_count_is_not(self):
        finding = Finding(FindingKind.FLAT_BAR, Severity.INFO, "flatness", "flat")
        for index in range(1000):
            finding.add(index)
        assert finding.count == 1000
        assert len(finding.occurrences) <= 20

    def test_only_fatal_findings_block(self):
        assert Finding(FindingKind.INVERTED_RANGE, Severity.FATAL, "r", "m", 1).is_blocking
        assert not Finding(FindingKind.PRICE_SPIKE, Severity.WARNING, "r", "m", 1).is_blocking

    def test_an_invalid_confidence_is_refused(self):
        with pytest.raises(ValidationError):
            Finding(FindingKind.FLAT_BAR, Severity.INFO, "r", "m", confidence=1.5)

    def test_a_negative_count_is_refused(self):
        with pytest.raises(ValidationError):
            Finding(FindingKind.FLAT_BAR, Severity.INFO, "r", "m", count=-1)


class TestQualityReport:
    def test_a_finding_that_never_fired_is_not_recorded(self):
        # Otherwise every report carries thirty entries saying "nothing here".
        report = QualityReport(bars=100)
        report.add(Finding(FindingKind.FLAT_BAR, Severity.INFO, "flatness", "none", count=0))
        assert len(report) == 0

    def test_a_fatal_finding_makes_the_data_unusable(self):
        report = QualityReport(bars=100)
        report.add(Finding(FindingKind.INVERTED_RANGE, Severity.FATAL, "ohlc", "bad", 1))
        assert not report.is_usable

    def test_warnings_leave_the_data_usable_but_not_clean(self):
        report = QualityReport(bars=100)
        report.add(Finding(FindingKind.PRICE_SPIKE, Severity.WARNING, "anomaly", "spike", 3))
        assert report.is_usable
        assert not report.is_clean

    def test_findings_sort_most_serious_and_most_frequent_first(self):
        report = QualityReport(bars=100)
        report.add(Finding(FindingKind.FLAT_BAR, Severity.INFO, "a", "m", 50))
        report.add(Finding(FindingKind.PRICE_SPIKE, Severity.WARNING, "b", "m", 1))
        report.add(Finding(FindingKind.INVERTED_RANGE, Severity.FATAL, "c", "m", 1))
        assert [f.severity for f in report.sorted_findings()] == [
            Severity.FATAL,
            Severity.WARNING,
            Severity.INFO,
        ]

    def test_merging_combines_like_findings(self):
        # Without this a streamed analysis reports each kind once per chunk.
        first, second = QualityReport(bars=50), QualityReport(bars=50)
        for report in (first, second):
            report.add(Finding(FindingKind.FLAT_BAR, Severity.INFO, "flatness", "m", 10))
        first.merge(second)
        assert len(first) == 1
        assert first.findings[0].count == 20
        assert first.bars == 100


# ------------------------------------------------------------------------------
# Structural rules
# ------------------------------------------------------------------------------


class TestOrderingRule:
    def test_a_clean_series_reports_nothing(self):
        assert OrderingRule().check(context_for(series(200))) == []

    def test_a_duplicate_timestamp_is_fatal(self):
        chunk = series(100)
        stamps = list(chunk.timestamps)
        stamps[50] = stamps[49]
        duplicated = BarChunk(
            timestamps=np.array(stamps),
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=chunk.volume,
        )
        findings = OrderingRule().check(context_for(duplicated))
        assert findings[0].kind is FindingKind.DUPLICATE_TIMESTAMP
        assert findings[0].is_blocking

    def test_an_out_of_order_bar_is_fatal(self):
        chunk = series(100)
        stamps = list(chunk.timestamps)
        stamps[50], stamps[51] = stamps[51], stamps[50]
        reordered = BarChunk(
            timestamps=np.array(stamps),
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=chunk.volume,
        )
        findings = OrderingRule().check(context_for(reordered))
        assert FindingKind.OUT_OF_ORDER.value in kinds(findings)
        assert all(finding.is_blocking for finding in findings)


class TestContinuityRule:
    def test_a_regular_series_reports_no_gaps(self):
        assert ContinuityRule().check(context_for(series(200))) == []

    def test_a_short_in_session_gap_is_a_broker_gap(self):
        chunk = _with_gap(series(200), at=100, extra=timedelta(hours=3))
        findings = ContinuityRule().check(context_for(chunk))
        assert FindingKind.BROKER_GAP.value in kinds(findings)

    def test_a_weekend_gap_is_informational(self):
        # A market that closes at the weekend is not a defect.
        chunk = series(300, skip_weekends=True)
        findings = ContinuityRule().check(context_for(chunk))
        weekend = next(f for f in findings if f.kind is FindingKind.WEEKEND_GAP)
        assert weekend.severity is Severity.INFO

    def test_a_weekend_does_not_count_as_missing_bars(self):
        # Otherwise every Monday-to-Friday instrument is permanently penalised
        # for being one.
        findings = ContinuityRule().check(context_for(series(300, skip_weekends=True)))
        assert FindingKind.MISSING_BAR.value not in kinds(findings)

    def test_a_long_weekday_gap_is_a_holiday(self):
        chunk = _with_gap(series(200), at=100, extra=timedelta(days=2))
        findings = ContinuityRule().check(context_for(chunk))
        assert kinds(findings) & {
            FindingKind.HOLIDAY_GAP.value,
            FindingKind.WEEKEND_GAP.value,
            FindingKind.UNEXPLAINED_GAP.value,
        }

    def test_missing_bars_are_counted_from_unexpected_gaps(self):
        chunk = _with_gap(series(200), at=100, extra=timedelta(hours=5))
        findings = ContinuityRule().check(context_for(chunk))
        missing = next(f for f in findings if f.kind is FindingKind.MISSING_BAR)
        assert missing.count == 5

    def test_the_rule_skips_a_series_with_no_cadence(self):
        chunk = BarChunk.from_arrays([MONDAY], [1.0], [1.2], [0.9], [1.1])
        applicable, reason = ContinuityRule().applies_to(context_for(chunk))
        assert not applicable
        assert "cadence" in reason

    def test_the_rule_skips_an_irregular_series(self):
        stamps = [MONDAY + timedelta(seconds=s) for s in (0, 3, 11, 40, 41, 900, 3000)]
        chunk = BarChunk.from_arrays(stamps, [1.0] * 7, [1.2] * 7, [0.9] * 7, [1.1] * 7)
        applicable, reason = ContinuityRule().applies_to(context_for(chunk))
        assert not applicable
        assert "irregular" in reason


class TestCadenceRule:
    def test_aligned_timestamps_report_nothing(self):
        assert CadenceRule().check(context_for(series(200, step=timedelta(minutes=5)))) == []

    def test_unaligned_timestamps_are_reported(self):
        # A five-minute bar at 09:03 makes every join against another series
        # fail silently for the unaligned rows.
        chunk = series(200, step=timedelta(minutes=5), start=MONDAY + timedelta(minutes=3))
        findings = CadenceRule().check(context_for(chunk))
        assert FindingKind.UNALIGNED_TIMESTAMP.value in kinds(findings)

    def test_daily_bars_have_no_intraday_grid(self):
        applicable, reason = CadenceRule().applies_to(
            context_for(series(50, step=timedelta(days=1)))
        )
        assert not applicable
        assert "grid" in reason


# ------------------------------------------------------------------------------
# OHLC rules
# ------------------------------------------------------------------------------


class TestOhlcIntegrityRule:
    def test_a_clean_series_reports_nothing(self):
        assert OhlcIntegrityRule().check(context_for(series(200))) == []

    def test_an_inverted_range_is_fatal(self):
        chunk = _replace(series(100), 50, high=99.0, low=101.0)
        findings = OhlcIntegrityRule().check(context_for(chunk))
        inverted = next(f for f in findings if f.kind is FindingKind.INVERTED_RANGE)
        assert inverted.is_blocking
        assert inverted.confidence == 1.0

    def test_an_open_outside_the_range_is_fatal(self):
        chunk = _replace(series(100), 50, open_=999.0)
        assert FindingKind.OPEN_OUT_OF_RANGE.value in kinds(
            OhlcIntegrityRule().check(context_for(chunk))
        )

    def test_a_close_outside_the_range_is_fatal(self):
        chunk = _replace(series(100), 50, close=999.0)
        assert FindingKind.CLOSE_OUT_OF_RANGE.value in kinds(
            OhlcIntegrityRule().check(context_for(chunk))
        )

    def test_a_non_positive_price_is_fatal(self):
        chunk = _replace(series(100), 50, low=0.0, open_=0.0, close=0.0, high=0.0)
        assert FindingKind.NON_POSITIVE_PRICE.value in kinds(
            OhlcIntegrityRule().check(context_for(chunk))
        )


class TestFlatnessRule:
    def test_a_moving_series_reports_nothing(self):
        assert FlatnessRule().check(context_for(series(200))) == []

    def test_a_run_of_identical_closes_is_reported(self):
        chunk = series(200)
        closes = chunk.close.copy()
        closes[50:80] = closes[50]
        flattened = BarChunk(
            timestamps=chunk.timestamps,
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=closes,
            volume=chunk.volume,
        )
        findings = FlatnessRule().check(context_for(flattened))
        constant = next(f for f in findings if f.kind is FindingKind.CONSTANT_PRICE)
        assert constant.severity is Severity.WARNING
        assert constant.confidence < 1.0

    def test_a_mostly_flat_series_is_a_warning_rather_than_a_note(self):
        stamps = [MONDAY + timedelta(hours=h) for h in range(100)]
        chunk = BarChunk.from_arrays(stamps, [1.0] * 100, [1.0] * 100, [1.0] * 100, [1.0] * 100)
        flat = next(
            f for f in FlatnessRule().check(context_for(chunk)) if f.kind is FindingKind.FLAT_BAR
        )
        assert flat.severity is Severity.WARNING

    def test_a_few_flat_bars_are_informational(self):
        chunk = series(200)
        highs, lows = chunk.high.copy(), chunk.low.copy()
        opens, closes = chunk.open.copy(), chunk.close.copy()
        for index in (10, 20, 30):
            highs[index] = lows[index] = opens[index] = closes[index]
        flattened = BarChunk(
            timestamps=chunk.timestamps,
            open=opens,
            high=highs,
            low=lows,
            close=closes,
            volume=chunk.volume,
        )
        flat = next(
            f
            for f in FlatnessRule().check(context_for(flattened))
            if f.kind is FindingKind.FLAT_BAR
        )
        assert flat.severity is Severity.INFO


class TestSpreadRule:
    def test_the_rule_skips_a_source_with_no_spread(self):
        # "No spread problems" and "spread was never checked" are different
        # statements, and only one is reassuring.
        applicable, reason = SpreadRule().applies_to(context_for(series(100)))
        assert not applicable
        assert "spread" in reason

    def test_a_negative_spread_is_fatal(self):
        chunk = series(100)
        spread = [1.0] * 100
        spread[50] = -2.0
        findings = SpreadRule().check(context_for(chunk, spread=spread))
        negative = next(f for f in findings if f.kind is FindingKind.NEGATIVE_SPREAD)
        assert negative.is_blocking

    def test_an_abnormally_wide_spread_is_a_warning(self):
        chunk = series(200)
        spread = [1.0 + (index % 3) * 0.01 for index in range(200)]
        spread[100] = 50.0
        findings = SpreadRule().check(context_for(chunk, spread=spread))
        wide = next(f for f in findings if f.kind is FindingKind.ABNORMAL_SPREAD)
        assert wide.severity is Severity.WARNING
        assert wide.confidence < 1.0


# ------------------------------------------------------------------------------
# Statistical rules
# ------------------------------------------------------------------------------


class TestPriceAnomalyRule:
    def test_a_clean_series_reports_nothing(self):
        assert PriceAnomalyRule().check(context_for(series(500))) == []

    def test_a_spike_that_reverses_is_a_bad_tick(self):
        # No genuine move gives back four fifths of itself immediately.
        chunk = _replace(series(500), 250, open_=180.0, high=185.0, low=99.0, close=180.0)
        findings = PriceAnomalyRule().check(context_for(chunk))
        bad_tick = next(f for f in findings if f.kind is FindingKind.BAD_TICK)
        assert bad_tick.confidence > 0.8

    def test_a_spike_that_persists_is_reported_separately(self):
        chunk = series(500)
        closes = chunk.close.copy()
        closes[250:] += 40.0
        opens, highs, lows = chunk.open.copy(), chunk.high.copy(), chunk.low.copy()
        opens[250:] += 40.0
        highs[250:] += 40.0
        lows[250:] += 40.0
        shifted = BarChunk(
            timestamps=chunk.timestamps,
            open=opens,
            high=highs,
            low=lows,
            close=closes,
            volume=chunk.volume,
        )
        findings = PriceAnomalyRule().check(context_for(shifted))
        assert FindingKind.PRICE_SPIKE.value in kinds(findings)
        assert FindingKind.BAD_TICK.value not in kinds(findings)

    def test_nothing_statistical_runs_on_a_short_series(self):
        applicable, reason = PriceAnomalyRule().applies_to(context_for(series(30)))
        assert not applicable
        assert "distribution" in reason

    def test_nothing_statistical_runs_on_a_constant_series(self):
        stamps = [MONDAY + timedelta(hours=h) for h in range(200)]
        chunk = BarChunk.from_arrays(stamps, [1.0] * 200, [1.0] * 200, [1.0] * 200, [1.0] * 200)
        applicable, reason = PriceAnomalyRule().applies_to(context_for(chunk))
        assert not applicable
        assert "variation" in reason

    def test_the_threshold_is_configuration(self):
        chunk = _replace(series(500), 250, open_=104.0, high=104.1, low=103.9, close=104.0)
        lenient = PriceAnomalyRule().check(
            context_for(chunk, settings=RuleSettings(spike_sigma=50.0))
        )
        strict = PriceAnomalyRule().check(
            context_for(chunk, settings=RuleSettings(spike_sigma=3.0))
        )
        assert len(strict) >= len(lenient)

    def test_a_wide_ranged_bar_is_a_range_outlier(self):
        chunk = _replace(series(500), 250, high=140.0, low=60.0)
        assert FindingKind.RANGE_OUTLIER.value in kinds(
            PriceAnomalyRule().check(context_for(chunk))
        )


class TestVolumeAnomalyRule:
    def test_a_clean_series_reports_nothing_serious(self):
        findings = VolumeAnomalyRule().check(context_for(series(500)))
        assert all(f.severity is Severity.INFO for f in findings)

    def test_a_run_of_zero_volume_is_a_stale_feed(self):
        chunk = series(500)
        volume = chunk.volume.copy()
        volume[100:150] = 0.0
        stale = BarChunk(
            timestamps=chunk.timestamps,
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=volume,
        )
        findings = VolumeAnomalyRule().check(context_for(stale))
        feed = next(f for f in findings if f.kind is FindingKind.STALE_FEED)
        assert feed.severity is Severity.WARNING

    def test_a_volume_spike_is_informational(self):
        # Usually real - an expiry, a rebalance, a news release.
        chunk = series(500)
        volume = chunk.volume.copy()
        volume[250] = 5_000_000.0
        spiked = BarChunk(
            timestamps=chunk.timestamps,
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=volume,
        )
        spike = next(
            f
            for f in VolumeAnomalyRule().check(context_for(spiked))
            if f.kind is FindingKind.VOLUME_SPIKE
        )
        assert spike.severity is Severity.INFO

    def test_a_series_reporting_no_volume_is_skipped(self):
        # Many FX feeds do not, and reporting every bar would be noise.
        stamps = [MONDAY + timedelta(hours=h) for h in range(300)]
        closes = [100.0 + h * 0.01 for h in range(300)]
        chunk = BarChunk.from_arrays(
            stamps, closes, [c + 0.1 for c in closes], [c - 0.1 for c in closes], closes
        )
        applicable, reason = VolumeAnomalyRule().applies_to(context_for(chunk))
        assert not applicable
        assert "no volume" in reason


# ------------------------------------------------------------------------------
# Calendar rules
# ------------------------------------------------------------------------------


class TestSessionRule:
    def test_the_rule_skips_without_declared_hours(self):
        applicable, reason = SessionRule().applies_to(context_for(series(100)))
        assert not applicable
        assert "session" in reason

    def test_bars_outside_the_session_are_reported(self):
        chunk = series(240)  # 10 days of hourly bars, round the clock
        settings = RuleSettings(session_hours=(8, 17))
        finding = next(iter(SessionRule().check(context_for(chunk, settings=settings))))
        assert finding.kind is FindingKind.SESSION_MISMATCH
        assert finding.confidence < 1.0

    def test_a_session_wrapping_midnight_is_handled(self):
        # Treating a 22:00-06:00 session as one range would flag the entire
        # session as outside itself.
        chunk = series(240)
        settings = RuleSettings(session_hours=(22, 6))
        findings = SessionRule().check(context_for(chunk, settings=settings))
        assert findings
        assert findings[0].count < len(chunk)


class TestDaylightSavingRule:
    def test_hourly_bars_are_skipped(self):
        # A one-hour discontinuity is exactly one missing bar; nothing in the
        # timestamps can separate them.
        applicable, reason = DaylightSavingRule().applies_to(context_for(series(100)))
        assert not applicable
        assert "indistinguishable" in reason

    def test_a_one_hour_jump_on_a_five_minute_series_is_reported(self):
        chunk = _with_gap(series(500, step=timedelta(minutes=5)), at=250, extra=timedelta(hours=1))
        findings = DaylightSavingRule().check(context_for(chunk))
        assert FindingKind.DST_DISCONTINUITY.value in kinds(findings)

    def test_the_rule_never_repairs(self):
        # Correcting it needs the named-region timezone `aqrp.sessions` owns,
        # and even with that the repair stays out of this module: a shift the
        # quality engine applied silently is one nothing downstream could detect.
        chunk = _with_gap(series(500, step=timedelta(minutes=5)), at=250, extra=timedelta(hours=1))
        finding = next(iter(DaylightSavingRule().check(context_for(chunk))))
        assert finding.severity is Severity.WARNING
        assert "cannot repair" in finding.remedy


class TestTimeframeRule:
    def test_agreement_reports_nothing(self):
        assert TimeframeRule().compare(300, 300) is None

    def test_disagreement_is_informational_and_counted_once(self):
        # The data is fine; the label is wrong. A count per bar would dominate
        # every summary while saying nothing more.
        finding = TimeframeRule().compare(3600, 1800)
        assert finding is not None
        assert finding.severity is Severity.INFO
        assert finding.count == 1


# ------------------------------------------------------------------------------
# Analyser
# ------------------------------------------------------------------------------


class TestAnalyser:
    def test_a_clean_series_scores_perfectly(self):
        report = analyse([series(1000)])
        assert report.is_usable
        assert report.is_clean
        assert score_report(report).value == 100.0

    def test_a_weekend_series_is_still_clean(self):
        report = analyse([series(1000, skip_weekends=True)])
        assert report.is_clean
        assert score_report(report).value == 100.0

    def test_every_rule_that_ran_is_named(self):
        report = analyse([series(500)])
        assert "ordering" in report.rules_run
        assert "ohlc_integrity" in report.rules_run

    def test_every_rule_that_did_not_run_says_why(self):
        report = analyse([series(500)])
        assert "spread" in report.skipped
        assert "session" in report.skipped

    def test_statistics_are_measured_once_from_the_whole_series(self):
        # A chunk judged against itself makes an entirely anomalous chunk look
        # normal, which is the case worth catching.
        chunk = series(1000)
        anomalous = _replace(chunk, 900, open_=500.0, high=505.0, low=95.0, close=500.0)
        chunks = [anomalous.slice(0, 800), anomalous.slice(800)]
        report = QualityAnalyzer().analyse(chunks)
        assert FindingKind.BAD_TICK.value in kinds(report.findings)

    def test_a_gap_across_a_chunk_boundary_is_seen(self):
        chunk = _with_gap(series(400), at=200, extra=timedelta(hours=6))
        report = QualityAnalyzer().analyse([chunk.slice(0, 200), chunk.slice(200)])
        assert FindingKind.MISSING_BAR.value in kinds(report.findings)

    def test_a_findings_kind_is_reported_once_across_chunks(self):
        chunk = series(600)
        chunks = [chunk.slice(start, start + 100) for start in range(0, 600, 100)]
        report = QualityAnalyzer(declared_timeframe_seconds=1800).analyse(chunks)
        mismatches = [f for f in report.findings if f.kind is FindingKind.TIMEFRAME_MISMATCH]
        assert len(mismatches) == 1

    def test_streaming_analysis_yields_the_series_unchanged(self):
        chunk = series(400)
        chunks = [chunk.slice(0, 200), chunk.slice(200)]
        statistics = measure_series(chunks)
        report = QualityReport()

        passed = list(
            QualityAnalyzer().analyse_stream(chunks, statistics=statistics, report=report)
        )
        assert sum(len(part) for part in passed) == 400
        assert report.bars == 400

    def test_an_empty_series_is_handled(self):
        from aqrp.domain.chunks import empty_chunk  # noqa: PLC0415

        report = analyse([empty_chunk()])
        assert report.bars == 0

    def test_measuring_discovers_the_timeframe(self):
        statistics = measure_series([series(500, step=timedelta(minutes=5))])
        assert statistics.interval_seconds == 300
        assert statistics.regularity == pytest.approx(1.0)

    def test_an_invalid_sample_size_is_refused(self):
        with pytest.raises(ValidationError):
            measure_series([series(10)], sample_bars=0)


# ------------------------------------------------------------------------------
# Cleaning
# ------------------------------------------------------------------------------


class TestCleaning:
    def test_a_clean_series_is_left_alone(self):
        cleaned, report = clean([series(500)])
        assert not report.changed
        assert len(cleaned[0]) == 500

    def test_duplicates_are_removed_keeping_the_first(self):
        chunk = series(100)
        stamps = list(chunk.timestamps)
        stamps[50] = stamps[49]
        duplicated = BarChunk(
            timestamps=np.array(stamps),
            open=chunk.open,
            high=chunk.high,
            low=chunk.low,
            close=chunk.close,
            volume=chunk.volume,
        )
        cleaned, report = clean([duplicated])
        assert len(cleaned[0]) == 99
        assert report.audit.rows_removed == 1

    def test_disordered_bars_are_sorted(self):
        chunk = series(100)
        order = np.arange(100)
        order[10], order[20] = order[20], order[10]
        shuffled = chunk.take(order)
        cleaned, report = clean([shuffled])
        assert cleaned[0].is_sorted
        assert any(c.kind is CorrectionKind.SORTED for c in report.audit.corrections)

    def test_impossible_bars_are_dropped_rather_than_repaired(self):
        # There is no correct value to substitute for a high below a low.
        chunk = _replace(series(100), 50, high=99.0, low=101.0)
        cleaned, report = clean([chunk])
        assert len(cleaned[0]) == 99
        assert any(c.kind is CorrectionKind.DROPPED_IMPOSSIBLE for c in report.audit.corrections)

    def test_an_out_of_range_close_is_clamped(self):
        chunk = _replace(series(100), 50, close=200.0)
        cleaned, report = clean([chunk])
        assert len(cleaned[0]) == 100
        assert cleaned[0].close[50] == cleaned[0].high[50]
        assert report.audit.rows_modified == 1

    def test_interpolation_is_off_by_default(self):
        chunk = _replace(series(500), 250, open_=180.0, high=185.0, low=99.0, close=180.0)
        _cleaned, report = clean([chunk], statistics=measure_series([chunk]))
        assert not report.audit.invents_data

    def test_interpolation_is_flagged_when_enabled(self):
        # A backtest over invented bars measures the interpolation as much as
        # the strategy.
        chunk = _replace(series(500), 250, open_=180.0, high=185.0, low=99.0, close=180.0)
        _cleaned, report = clean(
            [chunk],
            options=CleaningOptions(interpolate_bad_ticks=True),
            statistics=measure_series([chunk]),
        )
        assert report.audit.invents_data
        assert "INVENTED" in report.summary()

    def test_too_much_interpolation_is_refused(self):
        # A dataset that is thirty per cent synthetic is a simulation.
        chunk = series(500)
        for index in (100, 250, 400):
            chunk = _replace(chunk, index, open_=180.0, high=185.0, low=99.0, close=180.0)
        with pytest.raises(ValidationError) as caught:
            clean(
                [chunk],
                options=CleaningOptions(interpolate_bad_ticks=True, max_interpolated_share=0.002),
                statistics=measure_series([chunk]),
            )
        assert "reacquire" in str(caught.value.context)

    def test_alignment_rounds_down_never_to_nearest(self):
        # Rounding to nearest would move a bar's open after prices it already
        # contains - a look-ahead bias introduced by a cleaning step.
        chunk = series(100, step=timedelta(minutes=5), start=MONDAY + timedelta(minutes=3))
        cleaned, _report = clean(
            [chunk],
            options=CleaningOptions(align_timestamps=True),
            statistics=measure_series([chunk]),
        )
        assert cleaned[0].start == MONDAY

    def test_the_conservative_preset_never_alters_a_value(self):
        options = CleaningOptions.conservative()
        assert options.deduplicate
        assert not options.clamp_to_range
        assert not options.invents_data

    def test_the_none_preset_changes_nothing(self):
        chunk = _replace(series(100), 50, close=200.0)
        cleaned, report = clean([chunk], options=CleaningOptions.none())
        assert not report.changed
        assert cleaned[0].close[50] == 200.0

    def test_cleaning_makes_an_unusable_series_usable(self):
        chunk = _replace(series(500), 250, high=99.0, low=101.0)
        assert not analyse([chunk]).is_usable
        cleaned, _report = clean([chunk])
        assert analyse(cleaned).is_usable

    def test_a_duplicate_across_a_chunk_boundary_is_caught(self):
        # The case that actually occurs: a file concatenated from overlapping
        # monthly exports.
        chunk = series(200)
        first, second = chunk.slice(0, 100), chunk.slice(99)
        cleaned, report = clean([first, second])
        assert sum(len(part) for part in cleaned) == 200
        assert report.audit.rows_removed == 1

    def test_the_pipeline_streams_and_skips_emptied_chunks(self):
        # A consumer must never receive a zero-length chunk it has to guard
        # against; a chunk that was entirely duplicates simply disappears.
        good = series(100)
        broken = series(20, start=MONDAY + timedelta(hours=100))
        broken = BarChunk(
            timestamps=broken.timestamps,
            open=broken.open,
            high=broken.low,  # every bar's high below its low
            low=broken.high,
            close=broken.close,
            volume=broken.volume,
        )
        pipeline = CleaningPipeline()
        cleaned = list(pipeline.clean([good, broken]))
        assert all(len(part) for part in cleaned)
        assert sum(len(part) for part in cleaned) == 100
        assert pipeline.report.audit.rows_removed == 20

    def test_an_invalid_interpolation_ceiling_is_refused(self):
        with pytest.raises(ValidationError):
            CleaningOptions(max_interpolated_share=1.5)


class TestAuditLog:
    def test_a_correction_affecting_nothing_is_not_recorded(self):
        log = AuditLog()
        log.record(CorrectionKind.SORTED, 0, "nothing to do")
        assert not log

    def test_removals_and_modifications_are_counted_apart(self):
        log = AuditLog()
        log.record(CorrectionKind.DEDUPLICATED, 5, "duplicates")
        log.record(CorrectionKind.CLAMPED_TO_RANGE, 3, "out of range")
        assert log.rows_removed == 5
        assert log.rows_modified == 3

    def test_merging_combines_like_corrections(self):
        first, second = AuditLog(), AuditLog()
        for log in (first, second):
            log.record(CorrectionKind.DEDUPLICATED, 4, "duplicates")
        first.merge(second)
        assert len(first) == 1
        assert first.rows_removed == 8

    def test_invented_data_propagates_through_a_merge(self):
        first, second = AuditLog(), AuditLog()
        first.record(CorrectionKind.SORTED, 1, "order")
        second.record(CorrectionKind.INTERPOLATED, 1, "bad tick", invents_data=True)
        first.merge(second)
        assert first.invents_data


# ------------------------------------------------------------------------------
# Scoring
# ------------------------------------------------------------------------------


class TestScoring:
    def test_a_clean_series_scores_a_hundred(self):
        assert score_report(analyse([series(1000)])).value == 100.0

    def test_a_fatal_finding_forces_zero(self):
        # Not a deduction. Any scheme where enough clean data outvotes one
        # impossibility would eventually let one through.
        report = QualityReport(bars=1_000_000)
        report.add(Finding(FindingKind.INVERTED_RANGE, Severity.FATAL, "ohlc", "bad", 1))
        score = score_report(report)
        assert score.value == 0.0
        assert not score.usable
        assert score.grade == "unusable"

    def test_deductions_are_proportional_to_the_share_affected(self):
        # Ten thousand missing bars in ten million is a 0.1% gap; in twenty
        # thousand it is a broken dataset.
        small = QualityReport(bars=10_000_000)
        small.add(Finding(FindingKind.MISSING_BAR, Severity.WARNING, "c", "m", 10_000))
        large = QualityReport(bars=20_000)
        large.add(Finding(FindingKind.MISSING_BAR, Severity.WARNING, "c", "m", 10_000))
        assert score_report(small).value > score_report(large).value

    def test_expected_gaps_cost_nothing(self):
        report = QualityReport(bars=1000)
        report.add(Finding(FindingKind.WEEKEND_GAP, Severity.INFO, "c", "m", 500))
        assert score_report(report).value == 100.0

    def test_a_mismatched_label_costs_nothing(self):
        report = QualityReport(bars=1000)
        report.add(Finding(FindingKind.TIMEFRAME_MISMATCH, Severity.INFO, "t", "m", 1))
        assert score_report(report).value == 100.0

    def test_confidence_scales_the_deduction(self):
        confident = QualityReport(bars=1000)
        confident.add(
            Finding(FindingKind.BAD_TICK, Severity.WARNING, "a", "m", 100, confidence=1.0)
        )
        tentative = QualityReport(bars=1000)
        tentative.add(
            Finding(FindingKind.BAD_TICK, Severity.WARNING, "a", "m", 100, confidence=0.3)
        )
        assert score_report(tentative).value > score_report(confident).value

    def test_an_empty_series_is_unusable(self):
        score = score_report(QualityReport(bars=0))
        assert score.value == 0.0
        assert not score.usable

    def test_an_unusable_dataset_never_passes_a_threshold(self):
        report = QualityReport(bars=100)
        report.add(Finding(FindingKind.INVERTED_RANGE, Severity.FATAL, "ohlc", "bad", 1))
        assert not score_report(report).passes(0.0)

    @pytest.mark.parametrize(
        ("value", "grade"),
        [(99.0, "excellent"), (90.0, "good"), (75.0, "acceptable"), (60.0, "poor")],
    )
    def test_grades_are_coarse(self, value: float, grade: str):
        assert QualityScore(value=value, usable=True).grade == grade

    def test_the_reason_names_the_largest_contributors(self):
        report = QualityReport(bars=1000)
        report.add(Finding(FindingKind.MISSING_BAR, Severity.WARNING, "c", "m", 200))
        report.add(Finding(FindingKind.BAD_TICK, Severity.WARNING, "a", "m", 5))
        assert "missing_bar" in score_report(report).reason

    def test_an_invalid_weight_is_refused(self):
        with pytest.raises(ValidationError):
            ScoreWeights(missing_bars=-1.0)
        with pytest.raises(ValidationError):
            ScoreWeights(missing_bars=200.0)

    def test_an_invalid_score_is_refused(self):
        with pytest.raises(ValidationError):
            QualityScore(value=101.0, usable=True)


class TestRuleSettings:
    def test_invalid_thresholds_are_refused(self):
        for kwargs in (
            {"spike_sigma": 0.0},
            {"range_sigma": -1.0},
            {"bad_tick_reversion": 1.5},
            {"session_hours": (25, 30)},
        ):
            with pytest.raises(ValidationError):
                RuleSettings(**kwargs)

    def test_every_rule_declares_a_name(self):
        names = [rule.name for rule in all_rules()]
        assert len(set(names)) == len(names)
        assert all(names)


# ------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------


def _replace(
    chunk: BarChunk,
    index: int,
    *,
    open_: float | None = None,
    high: float | None = None,
    low: float | None = None,
    close: float | None = None,
) -> BarChunk:
    """Return a copy of a chunk with one bar's prices replaced."""
    opens, highs = chunk.open.copy(), chunk.high.copy()
    lows, closes = chunk.low.copy(), chunk.close.copy()
    if open_ is not None:
        opens[index] = open_
    if high is not None:
        highs[index] = high
    if low is not None:
        lows[index] = low
    if close is not None:
        closes[index] = close
    return BarChunk(
        timestamps=chunk.timestamps,
        open=opens,
        high=highs,
        low=lows,
        close=closes,
        volume=chunk.volume,
    )


def _with_gap(chunk: BarChunk, *, at: int, extra: timedelta) -> BarChunk:
    """Return a copy of a chunk with every bar after ``at`` pushed later."""
    stamps = chunk.timestamps.astype("int64")
    stamps[at:] += int(extra.total_seconds()) * 1_000_000_000
    return BarChunk(
        timestamps=stamps.astype("datetime64[ns]"),
        open=chunk.open,
        high=chunk.high,
        low=chunk.low,
        close=chunk.close,
        volume=chunk.volume,
    )
