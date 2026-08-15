"""End-to-end: a file on disk becomes labelled, cleaned, resampled bars.

The unit suites test each module against its own contract. This one tests that
the contracts *compose*: that a CSV read by Module 006, judged by Module 007,
labelled by Module 008 and converted by Module 009 produces a series a study
could actually use, and that every module's report survives the journey.

The synthetic instrument is a weekday-only FX series with a realistic session
shape - thin overnight, active through London, quiet at the weekend - because a
uniformly random series would make every session look identical and would test
the plumbing without testing the meaning.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from typer.testing import CliRunner

from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import concatenate
from aqrp.interfaces.cli.main import build_app
from aqrp.quality import analyse, score_report
from aqrp.resampling import (
    PartialPolicy,
    Resampler,
    ResampleRule,
    validate_resample,
)
from aqrp.sessions import (
    SessionEngine,
    measure_sessions,
    session_features,
    session_labels,
)

pytestmark = pytest.mark.integration

#: One trading week of one-minute bars, weekends excluded. A Monday safely in
#: the past, because the loader refuses a bar dated after the clock and a
#: fixture built around "recently" would start failing on a date nobody chose.
START = datetime(2025, 8, 4, 0, 0, tzinfo=UTC)
MINUTES = 5 * 24 * 60


def write_series(path, *, skip_weekend: bool = True) -> int:
    """Write a synthetic weekday FX series as a CSV, and return its row count.

    Args:
        path: Where to write.
        skip_weekend: Whether to omit Saturday and Sunday, as a real FX feed
            does.

    Returns:
        How many rows were written.
    """
    generator = np.random.default_rng(11)
    rows = []
    price = 1.1000
    for minute in range(MINUTES):
        moment = START + timedelta(minutes=minute)
        if skip_weekend and moment.weekday() >= 5:
            continue
        # Wider moves *and* wider bars during the London and New York hours,
        # which is what makes the session profile measurable rather than flat.
        active = 7 <= moment.hour < 21
        step = generator.normal(0.0, 0.00012 if active else 0.00003)
        price = max(0.5, price + step)
        swing = 0.00035 if active else 0.00008
        rows.append(
            {
                "time": moment.strftime("%Y-%m-%d %H:%M:%S"),
                "open": f"{price:.5f}",
                "high": f"{price + swing:.5f}",
                "low": f"{price - swing:.5f}",
                "close": f"{price:.5f}",
                "volume": str(int(generator.integers(40, 400) * (3 if active else 1))),
            }
        )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


@pytest.fixture(scope="module")
def series_file(tmp_path_factory):
    """Write the synthetic series once for the whole module."""
    path = tmp_path_factory.mktemp("data") / "EURUSD_M1.csv"
    write_series(path)
    return path


@pytest.fixture(scope="module")
def loaded(series_file):
    """Load the synthetic series into one chunk."""
    return concatenate(list(DataLoader(LoadOptions()).stream(series_file)))


class TestLoadThroughToBars:
    def test_the_file_loads_and_is_usable(self, loaded):
        assert len(loaded) > 6_000
        report = analyse([loaded])
        assert report.is_usable
        assert score_report(report).value > 0

    def test_every_bar_is_labelled_with_a_session(self, loaded):
        engine = SessionEngine.for_forex()
        labels = session_labels(loaded.timestamps, engine)
        assert len(labels) == len(loaded)
        # A weekday FX series should sit inside a macro session almost always.
        assert labels.coverage > 0.95
        assert labels.counts()["london"] > 0

    def test_the_session_profile_finds_the_active_hours(self, loaded):
        engine = SessionEngine.for_forex()
        table = measure_sessions(loaded, engine)
        assert table.coverage > 0.95
        # The series was generated with wider moves during London and New York,
        # so the overlap must carry more range per bar than the Sydney session.
        overlap = table["london_new_york_overlap"]
        sydney = table["sydney"]
        assert overlap.mean_range > sydney.mean_range

    def test_features_line_up_with_the_bars(self, loaded):
        engine = SessionEngine.for_forex()
        features = session_features(loaded, engine, ["london", "new_york"])
        for name, values in features.items():
            assert len(values) == len(loaded), name
        assert features["in_london"].sum() > 0
        assert set(np.unique(features["in_london"])) <= {0.0, 1.0}

    def test_the_weekend_is_absent_rather_than_labelled(self, loaded):
        engine = SessionEngine.for_forex()
        labels = session_labels(loaded.timestamps, engine)
        weekdays = loaded.timestamps.astype("datetime64[D]").astype("int64")
        # Epoch day 0 was a Thursday, weekday index 3.
        assert not np.any(((weekdays + 3) % 7) >= 5)
        assert labels.unlabelled < len(loaded) * 0.05


class TestResamplingThePipeline:
    @pytest.mark.parametrize("target", ["5m", "15m", "1h", "4h"])
    def test_every_intraday_target_conserves_the_series(self, loaded, target):
        resampler = Resampler(ResampleRule.of(target, "1m"))
        result = resampler.resample(loaded)
        verdict = validate_resample(loaded, result, resampler.plan(loaded.timestamps))
        assert verdict.ok, verdict.summary()
        assert result.chunk.volume.sum() == pytest.approx(loaded.volume.sum())
        assert result.chunk.high.max() == loaded.high.max()
        assert result.chunk.low.min() == loaded.low.min()

    def test_a_daily_conversion_produces_one_bar_per_weekday(self, loaded):
        result = Resampler(ResampleRule.of("1d", "1m")).resample(loaded)
        assert len(result) == 5
        assert result.metadata.source_bars.tolist() == [24 * 60] * 5

    def test_a_session_anchored_day_uses_the_session_hours(self, loaded):
        engine = SessionEngine.for_forex()
        resampler = Resampler(ResampleRule.of("1d", "1m", session="london"), engine)
        result = resampler.resample(loaded)
        assert len(result) == 5
        assert result.metadata.source_bars.tolist() == [540] * 5
        assert result.report.dropped_source == len(loaded) - 5 * 540
        verdict = validate_resample(loaded, result, resampler.plan(loaded.timestamps))
        assert verdict.ok, verdict.summary()

    def test_resampled_bars_can_be_relabelled_and_stay_consistent(self, loaded):
        engine = SessionEngine.for_forex()
        hourly = Resampler(ResampleRule.of("1h", "1m")).resample(loaded).chunk
        labels = session_labels(hourly.timestamps, engine)
        assert len(labels) == len(hourly)
        assert labels.coverage > 0.9

    def test_the_resampled_series_is_still_usable(self, loaded):
        hourly = Resampler(ResampleRule.of("1h", "1m")).resample(loaded).chunk
        report = analyse([hourly])
        assert report.is_usable

    def test_a_chunked_load_and_a_whole_load_agree(self, series_file):
        loader = DataLoader(LoadOptions(rows_per_chunk=1_024))
        resampler = Resampler(ResampleRule.of("1h", "1m"))
        streamed = [
            part for part in resampler.resample_stream(loader.stream(series_file)) if len(part)
        ]
        whole = resampler.resample(
            concatenate(list(DataLoader(LoadOptions()).stream(series_file)))
        ).chunk
        joined = np.concatenate([part.close for part in streamed])
        assert len(joined) == len(whole)
        assert np.array_equal(joined, whole.close)

    def test_partial_bars_can_be_excluded_end_to_end(self, loaded):
        engine = SessionEngine.for_forex()
        result = Resampler(
            ResampleRule.of("1d", "1m", session="london", partial=PartialPolicy.DROP), engine
        ).resample(loaded)
        assert len(result) == 5
        assert result.report.dropped_partial == 0


@pytest.fixture(scope="module")
def runner() -> CliRunner:
    """Return a Typer runner for the command tests."""
    return CliRunner()


class TestSessionCliIntegration:
    def test_at_reports_a_session(self, runner):
        result = runner.invoke(build_app(), ["--json", "sessions", "at", "2026-08-03T14:00Z"])
        assert result.exit_code == 0
        assert '"label": "london"' in result.output

    def test_day_lists_the_windows(self, runner):
        result = runner.invoke(build_app(), ["sessions", "day", "2026-08-03"])
        assert result.exit_code == 0
        assert "london" in result.output

    def test_calendars_lists_the_shipped_set(self, runner):
        result = runner.invoke(build_app(), ["sessions", "calendars"])
        assert result.exit_code == 0
        assert "XNYS" in result.output
        assert "CRYPTO" in result.output

    def test_holidays_lists_a_venue_year(self, runner):
        result = runner.invoke(
            build_app(), ["--json", "sessions", "holidays", "XNYS", "--year", "2026"]
        )
        assert result.exit_code == 0
        assert "2026-12-25" in result.output

    def test_an_unknown_venue_fails_cleanly(self, runner):
        result = runner.invoke(build_app(), ["sessions", "holidays", "XXXX"])
        assert result.exit_code == 1
        assert "no trading calendar" in result.output.lower()

    def test_profile_measures_a_file(self, runner, series_file):
        result = runner.invoke(build_app(), ["--json", "sessions", "profile", str(series_file)])
        assert result.exit_code == 0
        assert '"coverage"' in result.output

    def test_resample_converts_a_file(self, runner, series_file):
        result = runner.invoke(
            build_app(), ["sessions", "resample", str(series_file), "1h", "--check"]
        )
        assert result.exit_code == 0
        assert "valid" in result.output

    def test_resample_reports_an_illegal_conversion(self, runner, series_file):
        result = runner.invoke(build_app(), ["sessions", "resample", str(series_file), "tick"])
        assert result.exit_code == 1

    def test_an_unknown_catalogue_fails_cleanly(self, runner):
        result = runner.invoke(
            build_app(), ["sessions", "at", "2026-08-03T14:00Z", "--catalogue", "nonsense"]
        )
        assert result.exit_code == 1
        assert "unknown session catalogue" in result.output.lower()

    def test_a_malformed_instant_fails_cleanly(self, runner):
        result = runner.invoke(build_app(), ["sessions", "at", "not-a-time"])
        assert result.exit_code == 1


class TestConfigurationIntegration:
    def test_the_new_sections_are_part_of_the_platform_config(self):
        from aqrp.config.models import PlatformConfig  # noqa: PLC0415

        config = PlatformConfig()
        assert config.sessions.default_catalogue == "forex"
        assert config.resampling.label == "open"
        assert config.resampling.week_start == 0

    def test_an_exchange_catalogue_without_a_venue_is_refused(self):
        from pydantic import ValidationError as PydanticValidationError  # noqa: PLC0415

        from aqrp.config.models import SessionsConfig  # noqa: PLC0415

        with pytest.raises(PydanticValidationError, match="default_exchange is required"):
            SessionsConfig(default_catalogue="exchange")

    def test_the_sections_publish_a_schema(self):
        from aqrp.config.models import ResamplingConfig, SessionsConfig  # noqa: PLC0415

        sessions = SessionsConfig.model_json_schema()
        resampling = ResamplingConfig.model_json_schema()
        assert "default_catalogue" in sessions["properties"]
        assert "week_start" in resampling["properties"]
        # Every field carries the sentence an operator reads in `config schema`.
        for schema in (sessions, resampling):
            for name, field in schema["properties"].items():
                assert field.get("description"), name

    def test_the_sections_are_fingerprinted(self):
        from aqrp.config.models import PlatformConfig  # noqa: PLC0415

        payload = PlatformConfig().fingerprint_source()
        assert "sessions" in payload
        assert "resampling" in payload
