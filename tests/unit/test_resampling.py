"""Unit tests for the resampling engine.

The property most of these tests exist to protect is that **the answer does not
depend on how it was computed**. A resample has four execution modes and three
kinds of boundary; a study's numbers must not change because a file was read in
chunks rather than whole, or because a machine had more memory.

So the suite is built around comparisons rather than around fixtures with
expected values baked in. Where an expected value *is* written down it is one
that can be checked by hand: a four-hour bar over sixteen one-minute bars has a
high equal to the largest of sixteen numbers, and 8 March 2026 has 23 hours in
New York.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pytest

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.domain.chunks import BarChunk, empty_chunk, iter_slices
from aqrp.domain.timeframe import Timeframe
from aqrp.resampling import (
    TICK,
    Aggregation,
    BarLabel,
    PartialPolicy,
    Resampler,
    ResampleRule,
    StreamingResampler,
    TickPrice,
    TimeframeClass,
    aggregate_columns,
    aggregation_for,
    calendar_plan,
    can_resample,
    classify,
    coarser_than,
    fixed_plan,
    parse_timeframe,
    require_resample,
    resample,
    resample_ticks,
    session_plan,
    supported_names,
    ticks_to_chunk,
    validate_resample,
)
from aqrp.sessions import SessionEngine, resolve_zone

pytestmark = pytest.mark.unit


def bars(start: str, end: str, step: np.timedelta64, *, seed: int = 7) -> BarChunk:
    """Build a synthetic series with reproducible pseudo-random prices."""
    stamps = np.arange(np.datetime64(start, "ns"), np.datetime64(end, "ns"), step)
    generator = np.random.default_rng(seed)
    close = 1.0 + np.cumsum(generator.normal(0.0, 0.001, len(stamps)))
    spread = np.abs(generator.normal(0.0, 0.002, len(stamps))) + 0.0005
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 100, len(stamps)).astype(float),
    )


def reference(chunk: BarChunk, groups: list[list[int]]) -> dict[str, list[float]]:
    """Aggregate by an explicit Python loop, as the arithmetic reference."""
    return {
        "open": [float(chunk.open[group[0]]) for group in groups],
        "high": [float(max(chunk.high[index] for index in group)) for group in groups],
        "low": [float(min(chunk.low[index] for index in group)) for group in groups],
        "close": [float(chunk.close[group[-1]]) for group in groups],
        "volume": [float(sum(chunk.volume[index] for index in group)) for group in groups],
    }


# ==============================================================================
# Timeframes and legality
# ==============================================================================
class TestTimeframes:
    def test_the_tick_sentinel_parses_from_every_spelling(self):
        for spelling in ("tick", "TICKS", " t ", "tk"):
            assert parse_timeframe(spelling) is TICK

    def test_a_timeframe_passes_through_unchanged(self):
        timeframe = Timeframe.parse("15m")
        assert parse_timeframe(timeframe) is timeframe

    @pytest.mark.parametrize(
        ("spelling", "expected"),
        [
            ("tick", TimeframeClass.TICK),
            ("1s", TimeframeClass.FIXED),
            ("4h", TimeframeClass.FIXED),
            ("1d", TimeframeClass.CALENDAR),
            ("1w", TimeframeClass.CALENDAR),
            ("1mo", TimeframeClass.CALENDAR),
        ],
    )
    def test_timeframes_are_classified(self, spelling, expected):
        assert classify(parse_timeframe(spelling)) is expected

    def test_a_one_second_bar_is_not_the_tick_sentinel(self):
        assert classify(Timeframe.parse("1s")) is TimeframeClass.FIXED

    @pytest.mark.parametrize(
        ("source", "target"),
        [
            ("1m", "5m"),
            ("15m", "1h"),
            ("1h", "4h"),
            ("30m", "1d"),
            ("4h", "1w"),
            ("1d", "1w"),
            ("1d", "1mo"),
            ("tick", "1mo"),
            ("5m", "5m"),
        ],
    )
    def test_legal_conversions_are_allowed(self, source, target):
        assert can_resample(parse_timeframe(source), parse_timeframe(target))
        require_resample(parse_timeframe(source), parse_timeframe(target))

    @pytest.mark.parametrize(
        ("source", "target", "reason"),
        [
            ("1h", "5m", "finer"),
            ("7m", "1h", "divide"),
            ("7m", "1d", "divide"),
            ("1d", "4h", "calendar timeframe into a fixed"),
            ("1w", "1mo", "do not nest"),
            ("1h", "tick", "cannot be produced"),
        ],
    )
    def test_illegal_conversions_are_refused_with_a_reason(self, source, target, reason):
        assert not can_resample(parse_timeframe(source), parse_timeframe(target))
        with pytest.raises(ValidationError, match=reason):
            require_resample(parse_timeframe(source), parse_timeframe(target))

    def test_coarser_timeframes_are_enumerated_in_order(self):
        targets = [item.canonical for item in coarser_than(Timeframe.parse("30m"))]
        assert targets == ["30m", "1h", "2h", "4h", "1d", "1w", "1mo"]

    def test_every_shipped_timeframe_is_named(self):
        names = supported_names()
        assert names[0] == "tick"
        for expected in ("1s", "5s", "15s", "30s", "1m", "5m", "15m", "1h", "4h", "1d", "1mo"):
            assert expected in names

    def test_a_calendar_timeframe_has_no_exact_second_count(self):
        from aqrp.resampling.timeframes import fixed_seconds  # noqa: PLC0415

        assert fixed_seconds(Timeframe.parse("4h")) == 14_400
        with pytest.raises(ValidationError, match="fixed-duration"):
            fixed_seconds(Timeframe.parse("1d"))


class TestResampleRules:
    def test_a_rule_reports_its_expected_source_count(self):
        assert ResampleRule.of("1h", "5m").expected_source_bars() == 12
        assert ResampleRule.of("4h", "15m").expected_source_bars() == 16
        assert ResampleRule.of("4h").expected_source_bars() == 0

    def test_an_illegal_conversion_is_refused_at_construction(self):
        with pytest.raises(ValidationError, match="divide the target evenly"):
            ResampleRule.of("1h", "7m")

    def test_a_source_can_be_declared_later(self):
        rule = ResampleRule.of("1h").with_source("15m")
        assert rule.expected_source_bars() == 4

    def test_a_session_anchor_needs_a_calendar_target(self):
        with pytest.raises(ValidationError, match="daily or coarser"):
            ResampleRule.of("1h", session="london")
        assert ResampleRule.of("1d", session="london").is_session_anchored

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"timezone": "Mars/Olympus"},
            {"week_start": 7},
            {"week_start": -1},
            {"min_completeness": 1.5},
            {"min_completeness": -0.1},
        ],
    )
    def test_a_malformed_rule_is_refused(self, kwargs):
        with pytest.raises(ValidationError):
            ResampleRule.of("1h", **kwargs)

    def test_a_rule_describes_itself_completely(self):
        rule = ResampleRule.of(
            "1d",
            "5m",
            timezone="America/New_York",
            label=BarLabel.CLOSE,
            partial=PartialPolicy.DROP,
            min_completeness=0.5,
            columns={"spread": Aggregation.MAX},
        )
        described = rule.describe()
        assert described["target"] == "1d"
        assert described["source"] == "5m"
        assert described["timezone"] == "America/New_York"
        assert described["label"] == "close"
        assert described["partial"] == "drop"
        assert described["min_completeness"] == 0.5
        assert described["columns"] == {"spread": "max"}
        assert "5m -> 1d" in str(rule)


# ==============================================================================
# Fixed boundaries and aggregation
# ==============================================================================
class TestFixedResampling:
    def test_ohlcv_matches_a_hand_written_aggregation(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m")
        groups = [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13, 14, 15]]
        expected = reference(chunk, groups)
        assert result.chunk.open.tolist() == expected["open"]
        assert result.chunk.high.tolist() == expected["high"]
        assert result.chunk.low.tolist() == expected["low"]
        assert result.chunk.close.tolist() == expected["close"]
        assert result.chunk.volume.tolist() == pytest.approx(expected["volume"])

    def test_bars_are_stamped_at_their_bucket_open(self):
        chunk = bars("2026-08-03T00:07", "2026-08-03T02:00", np.timedelta64(1, "m"))
        result = resample(chunk, "1h", "1m")
        # The first source bar is at 00:07; the bar it belongs to is the 00:00 one.
        assert str(result.chunk.timestamps[0]) == "2026-08-03T00:00:00.000000000"

    def test_bars_can_be_stamped_at_their_bucket_close(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T02:00", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m", label=BarLabel.CLOSE)
        assert str(result.chunk.timestamps[0]) == "2026-08-03T01:00:00.000000000"

    def test_volume_is_conserved(self):
        chunk = bars("2026-08-03T00:00", "2026-08-05T00:00", np.timedelta64(5, "m"))
        result = resample(chunk, "4h", "5m")
        assert result.chunk.volume.sum() == pytest.approx(chunk.volume.sum())

    def test_the_series_extremes_are_preserved(self):
        chunk = bars("2026-08-03T00:00", "2026-08-05T00:00", np.timedelta64(5, "m"))
        result = resample(chunk, "4h", "5m")
        assert result.chunk.high.max() == chunk.high.max()
        assert result.chunk.low.min() == chunk.low.min()
        assert result.chunk.open[0] == chunk.open[0]
        assert result.chunk.close[-1] == chunk.close[-1]

    def test_an_anchor_shifts_the_grid(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T08:00", np.timedelta64(1, "h"))
        plain = fixed_plan(chunk.timestamps, Timeframe.parse("4h"))
        anchored = fixed_plan(chunk.timestamps, Timeframe.parse("4h"), anchor=time(2, 0))
        assert str(plain.open_timestamps()[0]) == "2026-08-03T00:00:00.000000000"
        assert str(anchored.open_timestamps()[0]) == "2026-08-02T22:00:00.000000000"

    def test_a_gap_produces_no_empty_bar(self):
        stamps = np.array(
            ["2026-08-03T00:00", "2026-08-03T00:30", "2026-08-03T05:00"],
            dtype="datetime64[ns]",
        )
        chunk = BarChunk.from_arrays(
            stamps, [1.0, 1.1, 1.2], [1.5, 1.6, 1.7], [0.5, 0.6, 0.7], [1.1, 1.2, 1.3]
        )
        result = resample(chunk, "1h", "30m")
        assert len(result) == 2
        assert result.metadata.follows_gap.tolist() == [False, True]

    def test_the_same_timeframe_is_a_no_op(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T06:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1h", "1h")
        assert len(result) == len(chunk)
        assert np.array_equal(result.chunk.close, chunk.close)

    def test_an_empty_series_produces_an_empty_result(self):
        result = resample(empty_chunk(), "1h", "5m")
        assert len(result) == 0
        assert result.report.output_bars == 0
        assert len(result.metadata) == 0

    def test_a_single_bar_produces_a_single_bar(self):
        stamps = np.array(["2026-08-03T00:17"], dtype="datetime64[ns]")
        chunk = BarChunk.from_arrays(stamps, [1.0], [1.5], [0.5], [1.1], [10.0])
        result = resample(chunk, "1h", "1m")
        assert len(result) == 1
        assert result.chunk.volume.tolist() == [10.0]

    def test_duplicate_timestamps_land_in_one_bucket(self):
        stamps = np.array(
            ["2026-08-03T00:00", "2026-08-03T00:00", "2026-08-03T00:30"],
            dtype="datetime64[ns]",
        )
        chunk = BarChunk.from_arrays(
            stamps, [1.0, 1.1, 1.2], [1.5, 1.9, 1.7], [0.5, 0.6, 0.7], [1.1, 1.2, 1.3], [1, 2, 3]
        )
        result = resample(chunk, "1h", "30m")
        assert len(result) == 1
        assert result.chunk.high.tolist() == [1.9]
        assert result.chunk.volume.tolist() == [6.0]

    def test_an_unsorted_series_is_refused(self):
        stamps = np.array(["2026-08-03T01:00", "2026-08-03T00:00"], dtype="datetime64[ns]")
        chunk = BarChunk.from_arrays(stamps, [1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0])
        with pytest.raises(ValidationError, match="time-ordered"):
            resample(chunk, "1h", "30m")

    def test_a_wrong_dtype_is_refused(self):
        with pytest.raises(ValidationError, match="datetime64"):
            fixed_plan(np.array([1, 2, 3]), Timeframe.parse("1h"))

    def test_a_calendar_timeframe_is_refused_by_the_fixed_planner(self):
        stamps = np.array(["2026-08-03T00:00"], dtype="datetime64[ns]")
        with pytest.raises(ValidationError, match="fixed-duration timeframe"):
            fixed_plan(stamps, Timeframe.parse("1d"))

    @pytest.mark.parametrize("target", ["1m", "5m", "15m", "30m", "1h", "2h", "4h"])
    def test_every_fixed_target_conserves_volume(self, target):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(1, "m"))
        result = resample(chunk, target, "1m")
        assert result.chunk.volume.sum() == pytest.approx(chunk.volume.sum())
        assert result.chunk.is_strictly_sorted


# ==============================================================================
# Calendar boundaries
# ==============================================================================
class TestCalendarResampling:
    def test_a_utc_day_is_twenty_four_hours(self):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h")
        assert result.metadata.source_bars.tolist() == [24, 24, 24]

    def test_a_spring_forward_day_is_twenty_three_hours(self):
        chunk = bars("2026-03-06T00:00", "2026-03-11T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h", timezone="America/New_York")
        # The series starts mid-day in New York, so the first bucket is short.
        assert result.metadata.source_bars.tolist()[1:5] == [24, 24, 23, 24]

    def test_a_fall_back_day_is_twenty_five_hours(self):
        chunk = bars("2026-10-30T00:00", "2026-11-04T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h", timezone="America/New_York")
        assert 25 in result.metadata.source_bars.tolist()

    def test_daily_boundaries_are_local_midnight(self):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h", timezone="America/New_York")
        zone = resolve_zone("America/New_York")
        for stamp in result.chunk.timestamps:
            moment = datetime.fromisoformat(str(stamp.astype("datetime64[s]"))).replace(tzinfo=UTC)
            local = moment.astimezone(zone)
            assert (local.hour, local.minute) == (0, 0)

    def test_a_month_is_its_own_number_of_days(self):
        chunk = bars("2026-01-01T00:00", "2026-05-01T00:00", np.timedelta64(1, "D"))
        result = resample(chunk, "1mo", "1d")
        assert result.metadata.source_bars.tolist() == [31, 28, 31, 30]

    def test_a_leap_february_has_twenty_nine_days(self):
        chunk = bars("2024-02-01T00:00", "2024-03-01T00:00", np.timedelta64(1, "D"))
        result = resample(chunk, "1mo", "1d")
        assert result.metadata.source_bars.tolist() == [29]

    def test_a_week_starts_on_the_stated_weekday(self):
        chunk = bars("2026-08-01T00:00", "2026-08-25T00:00", np.timedelta64(4, "h"))
        monday = resample(chunk, "1w", "4h", week_start=0)
        sunday = resample(chunk, "1w", "4h", week_start=6)
        for stamp in monday.chunk.timestamps:
            assert stamp.astype("datetime64[D]").astype(date).weekday() == 0
        for stamp in sunday.chunk.timestamps:
            assert stamp.astype("datetime64[D]").astype(date).weekday() == 6

    def test_weekly_and_monthly_conserve_volume(self):
        chunk = bars("2026-01-01T00:00", "2026-06-01T00:00", np.timedelta64(6, "h"))
        for target in ("1w", "1mo"):
            result = resample(chunk, target, "6h")
            assert result.chunk.volume.sum() == pytest.approx(chunk.volume.sum()), target

    def test_a_non_aligned_source_is_noted_rather_than_hidden(self):
        # In January New York is UTC-5, so local midnight is 05:00 UTC, which
        # does not fall on a four-hour grid anchored at UTC midnight.
        chunk = bars("2026-01-05T00:00", "2026-01-10T00:00", np.timedelta64(4, "h"))
        result = resample(chunk, "1d", "4h", timezone="America/New_York")
        assert result.report.notes
        assert "nominal" in result.report.notes[0]

    @pytest.mark.parametrize(
        ("start", "end", "step", "source"),
        [
            # August: New York is UTC-4, so local midnight is 04:00 UTC, which
            # does fall on a four-hour grid anchored at UTC midnight.
            ("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(4, "h"), "4h"),
            # An hourly source aligns with every whole-hour zone offset.
            ("2026-01-05T00:00", "2026-01-10T00:00", np.timedelta64(1, "h"), "1h"),
        ],
    )
    def test_an_aligned_source_is_not_noted(self, start, end, step, source):
        result = resample(bars(start, end, step), "1d", source, timezone="America/New_York")
        assert result.report.notes == ()

    def test_bars_are_never_split_even_when_a_boundary_falls_inside_one(self):
        chunk = bars("2026-01-05T00:00", "2026-01-10T00:00", np.timedelta64(4, "h"))
        result = resample(chunk, "1d", "4h", timezone="America/New_York")
        assert int(result.metadata.source_bars.sum()) == len(chunk)
        assert result.chunk.volume.sum() == pytest.approx(chunk.volume.sum())

    def test_a_fixed_timeframe_is_refused_by_the_calendar_planner(self):
        stamps = np.array(["2026-08-03T00:00"], dtype="datetime64[ns]")
        with pytest.raises(ValidationError, match="calendar timeframe"):
            calendar_plan(stamps, Timeframe.parse("1h"))

    def test_a_bad_week_start_is_refused(self):
        stamps = np.array(["2026-08-03T00:00"], dtype="datetime64[ns]")
        with pytest.raises(ValidationError, match="weekday index"):
            calendar_plan(stamps, Timeframe.parse("1w"), week_start=9)


# ==============================================================================
# Session-anchored boundaries
# ==============================================================================
class TestSessionAnchoredResampling:
    @pytest.fixture
    def engine(self) -> SessionEngine:
        return SessionEngine.for_forex()

    def test_one_bar_per_session_occurrence(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(30, "m"))
        result = Resampler(ResampleRule.of("1d", "30m", session="london"), engine).resample(chunk)
        assert len(result) == 5
        assert result.metadata.source_bars.tolist() == [18] * 5

    def test_bars_outside_every_occurrence_are_dropped_and_counted(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(30, "m"))
        result = Resampler(ResampleRule.of("1d", "30m", session="london"), engine).resample(chunk)
        assert result.report.dropped_source == len(chunk) - 5 * 18
        assert result.report.source_bars == len(chunk)

    def test_a_weekend_produces_nothing(self, engine):
        chunk = bars("2026-08-08T00:00", "2026-08-10T00:00", np.timedelta64(1, "h"))
        result = Resampler(ResampleRule.of("1d", "1h", session="london"), engine).resample(chunk)
        assert len(result) == 0
        assert result.report.dropped_source == len(chunk)

    def test_bars_open_and_close_with_the_session(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(30, "m"))
        result = Resampler(ResampleRule.of("1d", "30m", session="london"), engine).resample(chunk)
        for stamp in result.chunk.timestamps:
            assert str(stamp).endswith("T07:00:00.000000000")

    def test_an_engine_is_required(self):
        with pytest.raises(ValidationError, match="needs a session engine"):
            Resampler(ResampleRule.of("1d", session="london"))

    def test_an_unknown_session_is_refused(self, engine):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "h"))
        with pytest.raises(NotFoundError):
            Resampler(ResampleRule.of("1d", session="nowhere"), engine).resample(chunk)

    def test_the_plan_is_empty_when_no_window_intersects(self, engine):
        stamps = np.array(["2026-08-08T12:00"], dtype="datetime64[ns]")
        plan = session_plan(stamps, engine, "london")
        assert len(plan) == 0
        assert plan.dropped == 1


# ==============================================================================
# Auxiliary columns
# ==============================================================================
class TestAuxiliaryColumns:
    def test_the_shipped_policies_are_arithmetically_right(self):
        assert aggregation_for("tick_volume") is Aggregation.SUM
        assert aggregation_for("real_volume") is Aggregation.SUM
        assert aggregation_for("spread") is Aggregation.MEAN
        assert aggregation_for("open_interest") is Aggregation.LAST

    def test_an_unknown_column_is_refused(self):
        with pytest.raises(ValidationError, match="no shipped aggregation policy"):
            aggregation_for("mystery")

    def test_spread_averages_and_volumes_sum(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T02:00", np.timedelta64(30, "m"))
        columns = {
            "spread": np.array([2.0, 4.0, 1.0, 3.0]),
            "tick_volume": np.array([10.0, 20.0, 30.0, 40.0]),
            "real_volume": np.array([1.0, 2.0, 3.0, 4.0]),
        }
        result = Resampler(ResampleRule.of("1h", "30m")).resample(chunk, columns)
        assert result.columns["spread"].tolist() == [3.0, 2.0]
        assert result.columns["tick_volume"].tolist() == [30.0, 70.0]
        assert result.columns["real_volume"].tolist() == [3.0, 7.0]

    @pytest.mark.parametrize(
        ("policy", "expected"),
        [
            (Aggregation.SUM, [3.0, 7.0]),
            (Aggregation.MEAN, [1.5, 3.5]),
            (Aggregation.FIRST, [1.0, 3.0]),
            (Aggregation.LAST, [2.0, 4.0]),
            (Aggregation.MIN, [1.0, 3.0]),
            (Aggregation.MAX, [2.0, 4.0]),
        ],
    )
    def test_every_policy_reduces_as_declared(self, policy, expected):
        chunk = bars("2026-08-03T00:00", "2026-08-03T02:00", np.timedelta64(30, "m"))
        result = Resampler(ResampleRule.of("1h", "30m", columns={"custom": policy})).resample(
            chunk, {"custom": np.array([1.0, 2.0, 3.0, 4.0])}
        )
        assert result.columns["custom"].tolist() == expected

    def test_a_column_of_the_wrong_length_is_refused(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T02:00", np.timedelta64(30, "m"))
        with pytest.raises(ValidationError, match="does not match the series"):
            resample(chunk, "1h", "30m")  # sanity: no columns
            Resampler(ResampleRule.of("1h", "30m")).resample(chunk, {"spread": np.array([1.0])})

    def test_columns_can_be_aggregated_alone(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00", "ns"),
            np.datetime64("2026-08-03T02:00", "ns"),
            np.timedelta64(30, "m"),
        )
        plan = fixed_plan(stamps, Timeframe.parse("1h"))
        result = aggregate_columns({"tick_volume": np.array([1.0, 2.0, 3.0, 4.0])}, plan)
        assert result["tick_volume"].tolist() == [3.0, 7.0]

    def test_columns_of_different_lengths_are_refused(self):
        stamps = np.array(["2026-08-03T00:00"], dtype="datetime64[ns]")
        plan = fixed_plan(stamps, Timeframe.parse("1h"))
        with pytest.raises(ValidationError, match="different lengths"):
            aggregate_columns(
                {"spread": np.array([1.0]), "tick_volume": np.array([1.0, 2.0])}, plan
            )

    def test_columns_survive_a_session_anchored_resample(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(1, "h"))
        columns = {"tick_volume": np.ones(len(chunk))}
        result = Resampler(ResampleRule.of("1d", "1h", session="london"), engine).resample(
            chunk, columns
        )
        assert result.columns["tick_volume"].tolist() == [9.0, 9.0, 9.0]


# ==============================================================================
# Metadata and partial bars
# ==============================================================================
class TestBarMetadata:
    def test_completeness_is_measured_against_the_declared_source(self):
        stamps = np.array(
            ["2026-08-03T00:00", "2026-08-03T00:30", "2026-08-03T01:00"],
            dtype="datetime64[ns]",
        )
        chunk = BarChunk.from_arrays(
            stamps, [1.0, 1.0, 1.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]
        )
        result = resample(chunk, "1h", "30m")
        assert result.metadata.completeness.tolist() == [1.0, 0.5]
        assert result.metadata.is_partial.tolist() == [False, True]
        assert result.metadata.partial_count == 1

    def test_completeness_falls_back_to_the_modal_count(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T05:30", np.timedelta64(15, "m"))
        result = resample(chunk, "1h")
        # Five full hours of four bars, then a half hour of two.
        assert result.metadata.expected_bars.tolist() == [4] * 6
        assert result.metadata.is_partial.tolist() == [False] * 5 + [True]

    def test_the_first_and_last_source_timestamps_are_recorded(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T02:00", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m")
        assert str(result.metadata.first_source[0]) == "2026-08-03T00:00:00.000000000"
        assert str(result.metadata.last_source[0]) == "2026-08-03T00:45:00.000000000"

    def test_partial_bars_can_be_dropped(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T05:30", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m", partial=PartialPolicy.DROP)
        assert len(result) == 5
        assert result.report.dropped_partial == 1
        assert not result.metadata.is_partial.any()

    def test_only_a_trailing_partial_bar_can_be_dropped(self):
        stamps = np.concatenate(
            [
                np.arange(
                    np.datetime64("2026-08-03T00:00", "ns"),
                    np.datetime64("2026-08-03T00:30", "ns"),
                    np.timedelta64(15, "m"),
                ),
                np.arange(
                    np.datetime64("2026-08-03T01:00", "ns"),
                    np.datetime64("2026-08-03T02:15", "ns"),
                    np.timedelta64(15, "m"),
                ),
            ]
        )
        ones = np.ones(len(stamps))
        chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        result = resample(chunk, "1h", "15m", partial=PartialPolicy.DROP_LAST)
        # The 00:00 bar is partial and kept; the trailing 02:00 bar is dropped.
        assert result.metadata.is_partial.tolist() == [True, False]

    def test_a_completeness_threshold_widens_what_counts_as_complete(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T05:30", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m", min_completeness=0.4)
        assert not result.metadata.is_partial.any()

    def test_metadata_can_be_filtered_alongside_the_bars(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m")
        keep = np.array([True, False, True, False])
        selected = result.metadata.select(keep)
        assert len(selected) == 2

    def test_the_report_summarises_the_conversion(self):
        chunk = bars("2026-08-03T00:00", "2026-08-05T00:00", np.timedelta64(5, "m"))
        result = resample(chunk, "1h", "5m")
        described = result.report.describe()
        assert described["source_bars"] == len(chunk)
        assert described["output_bars"] == 48
        assert described["compression"] == pytest.approx(12.0)
        assert "5m -> 1h" in result.report.summary()
        assert result.report.bars_per_second > 0

    def test_a_report_carries_notes(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        result = resample(chunk, "1h", "15m")
        amended = result.report.with_notes("checked by hand")
        assert amended.notes == ("checked by hand",)

    def test_the_result_describes_itself(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        described = resample(chunk, "1h", "15m").describe()
        assert described["bars"] == 4
        assert described["metadata"]["bars"] == 4
        assert described["report"]["output_bars"] == 4


# ==============================================================================
# Execution modes must agree
# ==============================================================================
class TestExecutionModesAgree:
    @pytest.mark.parametrize("chunk_size", [7, 13, 60, 97, 1_000])
    def test_chunked_equals_vectorised(self, chunk_size):
        chunk = bars("2026-08-03T00:00", "2026-08-10T00:00", np.timedelta64(5, "m"))
        resampler = Resampler(ResampleRule.of("4h", "5m"))
        whole = resampler.resample(chunk).chunk
        parts = [
            part for part in resampler.resample_stream(iter_slices(chunk, chunk_size)) if len(part)
        ]
        assert sum(len(part) for part in parts) == len(whole)
        for column in ("open", "high", "low", "close", "volume"):
            joined = np.concatenate([getattr(part, column) for part in parts])
            assert np.array_equal(joined, getattr(whole, column)), column

    @pytest.mark.parametrize("target", ["1h", "1d"])
    def test_chunked_equals_vectorised_for_calendar_targets(self, target):
        chunk = bars("2026-08-03T00:00", "2026-08-20T00:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of(target, "15m", timezone="America/New_York"))
        whole = resampler.resample(chunk).chunk
        parts = [part for part in resampler.resample_stream(iter_slices(chunk, 41)) if len(part)]
        joined = np.concatenate([part.close for part in parts])
        assert np.array_equal(joined, whole.close)

    def test_holding_back_the_last_bucket_drops_exactly_one_bar(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(5, "m"))
        resampler = Resampler(ResampleRule.of("4h", "5m"))
        with_last = sum(len(p) for p in resampler.resample_stream(iter_slices(chunk, 50)))
        without = sum(
            len(p) for p in resampler.resample_stream(iter_slices(chunk, 50), carry_last=False)
        )
        assert with_last - without == 1

    def test_out_of_order_chunks_are_refused(self):
        first = bars("2026-08-03T02:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        second = bars("2026-08-03T00:00", "2026-08-03T01:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        with pytest.raises(ValidationError, match="not in time order"):
            list(resampler.resample_stream([first, second]))

    def test_empty_chunks_in_a_stream_are_skipped(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T04:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        parts = list(resampler.resample_stream([empty_chunk(), chunk, empty_chunk()]))
        assert sum(len(part) for part in parts) == 4

    @pytest.mark.parametrize("workers", [1, 2, 4])
    def test_parallel_equals_serial(self, workers):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(5, "m"))
        resampler = Resampler(ResampleRule.of("1h", "5m"))
        serial = resampler.resample_many([chunk, chunk, chunk], workers=1)
        parallel = resampler.resample_many([chunk, chunk, chunk], workers=workers)
        for one, other in zip(serial, parallel, strict=True):
            assert np.array_equal(one.chunk.close, other.chunk.close)

    def test_a_non_positive_worker_count_is_refused(self):
        with pytest.raises(ValidationError, match="worker count"):
            Resampler(ResampleRule.of("1h", "5m")).resample_many([], workers=0)

    def test_streaming_equals_vectorised(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(15, "m"))
        whole = resample(chunk, "1h", "15m").chunk
        feed = StreamingResampler(ResampleRule.of("1h", "15m"))
        emitted = []
        for bar in chunk.to_bars():
            completed = feed.push(bar.timestamp, bar.open, bar.high, bar.low, bar.close, bar.volume)
            if completed is not None:
                emitted.append(completed)
        final = feed.flush()
        if final is not None:
            emitted.append(final)
        assert len(emitted) == len(whole)
        assert [bar.close for bar in emitted] == whole.close.tolist()
        assert [bar.high for bar in emitted] == whole.high.tolist()
        assert [bar.volume for bar in emitted] == pytest.approx(whole.volume.tolist())

    def test_the_forming_bar_is_readable_but_never_emitted(self):
        feed = StreamingResampler(ResampleRule.of("1h", "15m"))
        assert feed.current() is None
        assert feed.push(datetime(2026, 8, 3, 0, 0, tzinfo=UTC), 1.0, 2.0, 0.5, 1.5, 10.0) is None
        forming = feed.current()
        assert forming is not None
        assert forming.timestamp.hour == 0
        assert feed.bars_in_progress == 1

    def test_a_backwards_feed_is_refused(self):
        feed = StreamingResampler(ResampleRule.of("1h", "15m"))
        feed.push(datetime(2026, 8, 3, 2, 0, tzinfo=UTC), 1.0, 1.0, 1.0, 1.0)
        with pytest.raises(ValidationError, match="out-of-order"):
            feed.push(datetime(2026, 8, 3, 0, 0, tzinfo=UTC), 1.0, 1.0, 1.0, 1.0)

    def test_a_naive_timestamp_is_refused(self):
        feed = StreamingResampler(ResampleRule.of("1h", "15m"))
        with pytest.raises(ValidationError, match="naive"):
            feed.push(datetime(2026, 8, 3, 0, 0), 1.0, 1.0, 1.0, 1.0)  # noqa: DTZ001 - a wall-clock reading is the input under test

    def test_a_streaming_bar_can_be_stamped_at_its_close(self):
        feed = StreamingResampler(ResampleRule.of("1h", "15m", label=BarLabel.CLOSE))
        feed.push(datetime(2026, 8, 3, 0, 0, tzinfo=UTC), 1.0, 1.0, 1.0, 1.0)
        forming = feed.current()
        assert forming is not None
        assert forming.timestamp == datetime(2026, 8, 3, 1, 0, tzinfo=UTC)

    def test_flushing_an_empty_feed_returns_nothing(self):
        assert StreamingResampler(ResampleRule.of("1h")).flush() is None


# ==============================================================================
# Ticks
# ==============================================================================
class TestTickAggregation:
    def test_ticks_become_degenerate_bars(self):
        chunk = ticks_to_chunk(
            ["2026-08-03T00:00:00", "2026-08-03T00:00:01"], [1.5, 1.6], [2.0, 3.0]
        )
        assert chunk.open.tolist() == chunk.high.tolist() == [1.5, 1.6]
        assert chunk.low.tolist() == chunk.close.tolist() == [1.5, 1.6]
        assert chunk.volume.tolist() == [2.0, 3.0]

    def test_omitted_volume_becomes_a_tick_count(self):
        result = resample_ticks(
            np.arange(
                np.datetime64("2026-08-03T00:00:00", "ns"),
                np.datetime64("2026-08-03T00:05:00", "ns"),
                np.timedelta64(10, "s"),
            ),
            ResampleRule.of("5m"),
            np.linspace(1.0, 1.03, 30),
        )
        assert result.chunk.volume.tolist() == [30.0]

    def test_the_bar_takes_the_first_and_last_print(self):
        stamps = np.array(
            [
                "2026-08-03T00:00:01",
                "2026-08-03T00:02:00",
                "2026-08-03T00:04:59",
            ],
            dtype="datetime64[ns]",
        )
        result = resample_ticks(stamps, ResampleRule.of("5m"), [1.0, 9.0, 2.0])
        assert result.chunk.open.tolist() == [1.0]
        assert result.chunk.high.tolist() == [9.0]
        assert result.chunk.low.tolist() == [1.0]
        assert result.chunk.close.tolist() == [2.0]

    def test_prints_at_one_instant_keep_arrival_order(self):
        stamps = np.array(["2026-08-03T00:00:00"] * 3, dtype="datetime64[ns]")
        result = resample_ticks(stamps, ResampleRule.of("1m"), [1.0, 5.0, 3.0])
        assert result.chunk.open.tolist() == [1.0]
        assert result.chunk.close.tolist() == [3.0]
        assert result.chunk.high.tolist() == [5.0]

    def test_the_mid_price_is_the_midpoint(self):
        chunk = ticks_to_chunk(["2026-08-03T00:00:00"], bid=[1.0], ask=[2.0], use=TickPrice.MID)
        assert chunk.close.tolist() == [1.5]

    @pytest.mark.parametrize(
        ("use", "kwargs"),
        [
            (TickPrice.TRADE, {}),
            (TickPrice.BID, {}),
            (TickPrice.ASK, {}),
            (TickPrice.MID, {"bid": [1.0]}),
        ],
    )
    def test_a_missing_price_column_is_refused(self, use, kwargs):
        with pytest.raises(ValidationError, match="was not supplied"):
            ticks_to_chunk(["2026-08-03T00:00:00"], use=use, **kwargs)

    def test_mismatched_bid_and_ask_are_refused(self):
        with pytest.raises(ValidationError, match="different lengths"):
            ticks_to_chunk(["2026-08-03T00:00:00"], bid=[1.0, 2.0], ask=[2.0], use=TickPrice.MID)

    def test_a_mismatched_volume_column_is_refused(self):
        with pytest.raises(ValidationError, match="does not match"):
            ticks_to_chunk(["2026-08-03T00:00:00"], [1.0], [1.0, 2.0])

    def test_unsorted_ticks_are_sorted_rather_than_refused(self):
        chunk = ticks_to_chunk(["2026-08-03T00:00:02", "2026-08-03T00:00:01"], [2.0, 1.0])
        assert chunk.is_sorted
        assert chunk.close.tolist() == [1.0, 2.0]


# ==============================================================================
# Validation
# ==============================================================================
class TestResampleValidation:
    def test_a_correct_conversion_passes_every_check(self):
        chunk = bars("2026-08-03T00:00", "2026-08-06T00:00", np.timedelta64(5, "m"))
        resampler = Resampler(ResampleRule.of("1h", "5m"))
        verdict = validate_resample(
            chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        )
        assert verdict.ok
        assert sorted(verdict.checks) == [
            "conservation",
            "containment",
            "endpoints",
            "extremes",
            "ordering",
            "volume",
        ]
        assert verdict.passed == 6
        assert "valid" in verdict.summary()

    def test_a_session_anchored_conversion_accounts_for_dropped_bars(self):
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(30, "m"))
        resampler = Resampler(ResampleRule.of("1d", "30m", session="london"), engine)
        verdict = validate_resample(
            chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        )
        assert verdict.ok
        assert verdict.accounted == len(chunk)

    def test_a_conversion_with_dropped_partial_bars_still_validates(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T05:30", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m", partial=PartialPolicy.DROP))
        verdict = validate_resample(
            chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        )
        assert verdict.ok

    def test_a_close_stamped_conversion_still_lands_on_a_boundary(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m", label=BarLabel.CLOSE))
        verdict = validate_resample(
            chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        )
        assert verdict.ok

    def test_an_empty_conversion_validates_trivially(self):
        resampler = Resampler(ResampleRule.of("1h", "5m"))
        empty = empty_chunk()
        verdict = validate_resample(
            empty, resampler.resample(empty), resampler.plan(empty.timestamps)
        )
        assert verdict.ok
        assert verdict.source_bars == 0

    def test_a_tampered_result_is_caught(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        result = resampler.resample(chunk)
        broken_high = result.chunk.high.copy()
        broken_high[3] += 5.0
        tampered = BarChunk(
            timestamps=result.chunk.timestamps,
            open=result.chunk.open,
            high=broken_high,
            low=result.chunk.low,
            close=result.chunk.close,
            volume=result.chunk.volume,
        )
        from aqrp.resampling.metadata import ResampleResult  # noqa: PLC0415

        verdict = validate_resample(
            chunk,
            ResampleResult(chunk=tampered, metadata=result.metadata, report=result.report),
            resampler.plan(chunk.timestamps),
        )
        assert not verdict.ok
        assert any("high" in failure for failure in verdict.failures)
        assert "INVALID" in verdict.summary()

    def test_a_tampered_volume_is_caught(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        result = resampler.resample(chunk)
        broken = result.chunk.volume.copy()
        broken[0] *= 2.0
        tampered = BarChunk(
            timestamps=result.chunk.timestamps,
            open=result.chunk.open,
            high=result.chunk.high,
            low=result.chunk.low,
            close=result.chunk.close,
            volume=broken,
        )
        from aqrp.resampling.metadata import ResampleResult  # noqa: PLC0415

        verdict = validate_resample(
            chunk,
            ResampleResult(chunk=tampered, metadata=result.metadata, report=result.report),
            resampler.plan(chunk.timestamps),
        )
        assert not verdict.ok
        assert verdict.checks["volume"] is False

    def test_a_verdict_describes_itself(self):
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        described = validate_resample(
            chunk, resampler.resample(chunk), resampler.plan(chunk.timestamps)
        ).describe()
        assert described["ok"] is True
        assert described["output_bars"] == 24


# ==============================================================================
# Boundary plans
# ==============================================================================
class TestBoundaryPlans:
    def test_a_plan_reports_its_groups(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00", "ns"),
            np.datetime64("2026-08-03T04:00", "ns"),
            np.timedelta64(15, "m"),
        )
        plan = fixed_plan(stamps, Timeframe.parse("1h"))
        assert len(plan) == 4
        assert plan.counts().tolist() == [4, 4, 4, 4]
        assert plan.starts.tolist() == [0, 4, 8, 12]
        assert plan.ends().tolist() == [3, 7, 11, 15]
        assert plan.kept == 16
        assert plan.dropped == 0
        assert bool(plan)

    def test_an_empty_plan_is_falsy_and_reports_nothing(self):
        plan = fixed_plan(np.zeros(0, dtype="datetime64[ns]"), Timeframe.parse("1h"))
        assert not plan
        assert len(plan) == 0
        assert plan.counts().size == 0
        assert plan.ends().size == 0
        assert plan.describe()["first_open"] is None

    def test_a_plan_describes_itself(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00", "ns"),
            np.datetime64("2026-08-03T04:00", "ns"),
            np.timedelta64(15, "m"),
        )
        described = fixed_plan(stamps, Timeframe.parse("1h")).describe()
        assert described["bars"] == 4
        assert described["source_bars"] == 16
        assert described["first_open"].startswith("2026-08-03T00:00")


# ==============================================================================
# Regression
# ==============================================================================
class TestRegressions:
    def test_a_chunk_boundary_does_not_create_a_spurious_bar(self):
        # The chunked path carries the open bucket forward. An earlier design
        # emitted it at every chunk boundary, producing one extra bar per chunk.
        chunk = bars("2026-08-03T00:00", "2026-08-04T00:00", np.timedelta64(1, "m"))
        resampler = Resampler(ResampleRule.of("1h", "1m"))
        for size in (59, 60, 61):
            parts = list(resampler.resample_stream(iter_slices(chunk, size)))
            assert sum(len(part) for part in parts) == 24, size

    def test_a_daily_bar_is_not_a_fixed_eighty_six_thousand_seconds(self):
        # Dividing the epoch by 86,400 puts an hour of one local day into the
        # next for half the year. The local date is computed first instead.
        chunk = bars("2026-03-06T00:00", "2026-03-12T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h", timezone="America/New_York")
        assert 23 in result.metadata.source_bars.tolist()
        assert 25 not in result.metadata.source_bars.tolist()

    def test_a_session_plan_maps_dropped_bars_back_to_source_positions(self):
        # The plan's offsets index the bars it kept. A chunked resample that
        # used them directly against the source would carry the wrong bars.
        engine = SessionEngine.for_forex()
        chunk = bars("2026-08-03T00:00", "2026-08-08T00:00", np.timedelta64(1, "h"))
        resampler = Resampler(ResampleRule.of("1d", "1h", session="london"), engine)
        whole = resampler.resample(chunk).chunk
        parts = [part for part in resampler.resample_stream(iter_slices(chunk, 37)) if len(part)]
        joined = np.concatenate([part.close for part in parts])
        assert np.array_equal(joined, whole.close)

    def test_a_month_boundary_is_the_first_of_the_month(self):
        chunk = bars("2026-01-15T00:00", "2026-03-20T00:00", np.timedelta64(6, "h"))
        result = resample(chunk, "1mo", "6h")
        assert [str(stamp)[:10] for stamp in result.chunk.timestamps] == [
            "2026-01-01",
            "2026-02-01",
            "2026-03-01",
        ]

    def test_the_bucket_open_survives_a_float_conversion(self):
        # Bucket instants are computed in integer nanoseconds. Via a float they
        # would drift by a few hundred nanoseconds, which is enough to put a bar
        # on the wrong side of a boundary.
        stamps = np.array(["2026-08-03T01:00:00.000000000"], dtype="datetime64[ns]")
        plan = fixed_plan(stamps, Timeframe.parse("1h"))
        assert str(plan.open_timestamps()[0]) == "2026-08-03T01:00:00.000000000"
        assert str(plan.close_timestamps()[0]) == "2026-08-03T02:00:00.000000000"

    def test_a_bar_exactly_on_a_session_open_is_inside_it(self):
        engine = SessionEngine.for_forex()
        stamps = np.array(["2026-08-03T07:00"], dtype="datetime64[ns]")
        plan = session_plan(stamps, engine, "london")
        assert len(plan) == 1
        assert plan.dropped == 0

    def test_a_bar_exactly_on_a_session_close_is_outside_it(self):
        engine = SessionEngine.for_forex()
        stamps = np.array(["2026-08-03T16:00"], dtype="datetime64[ns]")
        plan = session_plan(stamps, engine, "london")
        assert plan.dropped == 1


# ==============================================================================
# Edge cases
# ==============================================================================
class TestEdgeCases:
    def test_a_series_of_one_bucket_streams_without_emitting_early(self):
        chunk = bars("2026-08-03T00:00", "2026-08-03T00:45", np.timedelta64(15, "m"))
        resampler = Resampler(ResampleRule.of("1h", "15m"))
        parts = list(resampler.resample_stream(iter_slices(chunk, 1)))
        assert sum(len(part) for part in parts) == 1

    def test_a_zero_volume_series_aggregates(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00", "ns"),
            np.datetime64("2026-08-03T02:00", "ns"),
            np.timedelta64(15, "m"),
        )
        ones = np.ones(len(stamps))
        chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones)
        result = resample(chunk, "1h", "15m")
        assert result.chunk.volume.tolist() == [0.0, 0.0]

    def test_a_flat_series_produces_flat_bars(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00", "ns"),
            np.datetime64("2026-08-03T04:00", "ns"),
            np.timedelta64(15, "m"),
        )
        ones = np.ones(len(stamps))
        chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        result = resample(chunk, "1h", "15m")
        assert result.chunk.high.tolist() == result.chunk.low.tolist() == [1.0] * 4

    def test_a_year_of_minute_bars_resamples_to_the_right_shape(self):
        chunk = bars("2026-01-01T00:00", "2026-01-08T00:00", np.timedelta64(1, "m"))
        assert len(resample(chunk, "1h", "1m")) == 7 * 24
        assert len(resample(chunk, "1d", "1m")) == 7
        assert len(resample(chunk, "1w", "1m", week_start=0)) == 2

    def test_sub_second_bars_aggregate(self):
        stamps = np.arange(
            np.datetime64("2026-08-03T00:00:00", "ns"),
            np.datetime64("2026-08-03T00:00:10", "ns"),
            np.timedelta64(500, "ms"),
        )
        ones = np.ones(len(stamps))
        chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        result = resample(chunk, "5s", "1s")
        assert len(result) == 2
        assert result.chunk.volume.tolist() == [10.0, 10.0]

    def test_a_series_spanning_a_year_boundary_resamples(self):
        chunk = bars("2026-12-30T00:00", "2027-01-03T00:00", np.timedelta64(1, "h"))
        result = resample(chunk, "1d", "1h")
        assert len(result) == 4
        assert str(result.chunk.timestamps[2])[:10] == "2027-01-01"

    def test_a_resampler_describes_itself(self):
        engine = SessionEngine.for_forex()
        resampler = Resampler(ResampleRule.of("1d", session="london"), engine)
        described = resampler.describe()
        assert described["sessions"] == "forex"
        assert described["rule"]["session"] == "london"

    def test_a_resample_over_a_dst_gap_conserves_every_bar(self):
        # 29 March 2026 is Europe's spring forward; the local clock skips an
        # hour, so the local day is 23 hours and every bar must still land in it.
        chunk = bars("2026-03-28T00:00", "2026-03-31T00:00", np.timedelta64(30, "m"))
        result = resample(chunk, "1d", "30m", timezone="Europe/London")
        assert int(result.metadata.source_bars.sum()) == len(chunk)

    def test_a_resample_over_a_dst_overlap_conserves_every_bar(self):
        chunk = bars("2026-10-24T00:00", "2026-10-27T00:00", np.timedelta64(30, "m"))
        result = resample(chunk, "1d", "30m", timezone="Europe/London")
        assert int(result.metadata.source_bars.sum()) == len(chunk)

    def test_bucket_intervals_tile_without_overlapping(self):
        chunk = bars("2026-08-03T00:00", "2026-08-10T00:00", np.timedelta64(1, "h"))
        plan = Resampler(ResampleRule.of("1d", "1h")).plan(chunk.timestamps)
        opens = plan.opens
        closes = plan.closes
        assert np.all(closes[:-1] == opens[1:])
        assert np.all(closes > opens)

    def test_a_daily_bucket_is_a_calendar_day_apart(self):
        chunk = bars("2026-08-03T00:00", "2026-08-10T00:00", np.timedelta64(1, "h"))
        plan = Resampler(ResampleRule.of("1d", "1h")).plan(chunk.timestamps)
        spans = (plan.closes - plan.opens) / 1_000_000_000
        assert np.all(spans == timedelta(days=1).total_seconds())
