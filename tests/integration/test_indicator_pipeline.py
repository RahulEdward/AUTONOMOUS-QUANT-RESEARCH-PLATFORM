"""The indicator engine wired to everything below it.

The unit suite proves each piece in isolation. What this proves is the join: a
vendor file read by Module 006, judged by Module 007, resampled by Module 009,
featurised by Module 011 and turned into named conventions by Module 012, with
the same numbers arriving at the end of every path through it.

Three joins are worth testing and are not testable anywhere else.

**A real file becomes indicator values.** Every step between a CSV on disk and a
Bollinger band is somebody else's module, and the failure mode of a chain of
five is that each end works and the middle misaligns by one bar.

**One indicator set computes the same values through four routes** - the
indicator pipeline, a bare feature pipeline naming the same factories, the
chunked stream and the bar-at-a-time stream. A caller picks a route for reasons
that have nothing to do with the answer, so the answer must not depend on it.

**The command line reports what the library computes.** ``aqrp indicators`` is
what an operator and a scheduler both drive, and its ``--json`` contract is what
a script parses.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
from typer.testing import CliRunner

from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import concatenate, iter_slices
from aqrp.features import (
    FeatureContext,
    FeaturePipeline,
    FeatureRegistry,
    PipelineOptions,
)
from aqrp.indicators import (
    INDICATORS,
    IndicatorCache,
    IndicatorPipeline,
    IndicatorRegistry,
    IndicatorStream,
    StreamingSemantics,
)
from aqrp.interfaces.cli.commands import indicators as indicator_commands
from aqrp.interfaces.cli.main import build_app
from aqrp.quality import analyse
from aqrp.resampling import resample

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration

#: The set every route computes, chosen to span four categories, three smoothing
#: conventions and a multi-output channel.
SET = ("sma", "rsi", "atr", "bollinger_bands", "donchian_channels")


def write_bars(path: Path, count: int = 900) -> Path:
    """Write a clean hourly OHLCV CSV a vendor might have produced."""
    start = datetime(2015, 3, 2, tzinfo=UTC)
    lines = ["Date,Open,High,Low,Close,Volume"]
    for index in range(count):
        moment = start + timedelta(hours=index)
        price = 1.1000 + 0.02 * float(np.sin(index / 37.0)) + index / 200_000
        lines.append(
            f"{moment:%Y-%m-%d %H:%M:%S},{price:.5f},{price + 0.0004:.5f},"
            f"{price - 0.0004:.5f},{price + 0.0001:.5f},{1000 + (index % 97)}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def source(tmp_path: Path) -> FeatureContext:
    """Load a written file through Module 006 and hand back a context."""
    path = write_bars(tmp_path / "EURUSD_H1.csv")
    return FeatureContext(chunk=concatenate(list(DataLoader(LoadOptions()).stream(path))))


@pytest.fixture
def runner() -> CliRunner:
    """Return a Typer runner."""
    return CliRunner()


@pytest.fixture
def invoke(runner: CliRunner, project_root: Path, tmp_path: Path):
    """Return a helper that runs the CLI against the real repository."""

    def _invoke(*args: str, expect_success: bool = True):
        result = runner.invoke(
            build_app(),
            [
                "--root",
                str(project_root),
                "--profile",
                "testing",
                "--no-colour",
                "--set",
                f"paths.var_dir={tmp_path / 'var'}",
                *args,
            ],
        )
        if expect_success and result.exit_code != 0:
            pytest.fail(
                f"command failed ({result.exit_code}):\n{result.output}\n{result.exception}"
            )
        return result

    return _invoke


class TestFromFileToIndicator:
    def test_a_vendor_file_becomes_named_indicator_values(self, source: FeatureContext):
        assert analyse(iter_slices(source.chunk, 256)).is_usable

        result = IndicatorPipeline.of(*SET).build(source)

        assert len(result.frame) == len(source)
        assert result.is_usable
        assert result.warmup > 0
        for name in SET:
            for output in INDICATORS.get(name).output_names():
                column = result.values(name, output)
                assert np.isfinite(column[result.warmup :]).all(), f"{name}.{output}"

    def test_the_bands_bracket_their_own_middle_line(self, source: FeatureContext):
        # The cheapest end-to-end check that a channel was assembled the right
        # way round: an upper band below its middle is a sign error nothing else
        # in the chain would report.
        result = IndicatorPipeline.of("bollinger_bands", "donchian_channels").build(source)
        for name in ("bollinger_bands", "donchian_channels"):
            usable = slice(result.warmup, None)
            assert np.all(result.values(name, "upper")[usable] >= result.values(name)[usable])
            assert np.all(result.values(name, "lower")[usable] <= result.values(name)[usable])

    def test_a_coarser_timeframe_gives_a_different_but_valid_answer(
        self, source: FeatureContext
    ) -> None:
        # Resampling first is how a study asks for a daily RSI, and it must be a
        # different number rather than the same one relabelled.
        hourly = IndicatorPipeline.of("rsi").build(source)
        daily = IndicatorPipeline.of("rsi").build(
            FeatureContext(chunk=resample(source.chunk, "1d", "1h").chunk)
        )
        assert len(daily.frame) < len(hourly.frame)
        assert daily.is_usable
        assert np.isfinite(daily.values("rsi")[-1])


class TestEveryRouteAgrees:
    def test_the_indicator_pipeline_and_a_bare_feature_pipeline_agree(
        self, source: FeatureContext
    ) -> None:
        through_indicators = IndicatorPipeline.of(*SET).build(source).frame
        through_features = (
            FeaturePipeline.of(
                *(f"indicator.{name}" for name in SET),
                options=PipelineOptions(validate=False),
            )
            .build(source)
            .frame
        )
        assert set(through_indicators.names()) == set(through_features.names())
        for name in through_indicators.names():
            assert np.allclose(through_indicators[name], through_features[name], equal_nan=True), (
                name
            )

    def test_the_parallel_and_serial_modes_agree(self, source: FeatureContext):
        serial = IndicatorPipeline.of(*SET).build(source).frame
        parallel = (
            IndicatorPipeline.of(*SET, options=PipelineOptions(workers=4)).build(source).frame
        )
        for name in serial.names():
            assert np.allclose(serial[name], parallel[name], equal_nan=True), name

    def test_the_chunked_stream_reproduces_the_bounded_window_indicators(
        self, source: FeatureContext
    ) -> None:
        exact = tuple(
            name for name in SET if INDICATORS.get(name).streaming is StreamingSemantics.EXACT
        )
        pipeline = IndicatorPipeline.of(*exact)
        assert pipeline.inexact_indicators == ()
        whole = pipeline.build(source).frame
        pieces = list(pipeline.stream(iter_slices(source.chunk, 199)))
        for name in whole.names():
            streamed = np.concatenate([piece[name] for piece in pieces])
            start = pipeline.warmup
            assert np.allclose(streamed[start:], whole[name][start:], equal_nan=True), name

    def test_the_bar_at_a_time_stream_reproduces_them_too(self, source: FeatureContext):
        bound = INDICATORS.bind("donchian_channels", period=20)
        whole = bound.compute(source)
        updates = IndicatorStream(bound).extend(source.chunk)
        for output in bound.definition.outputs:
            streamed = np.array([update.values[output.name] for update in updates])
            assert np.allclose(streamed, whole[output.suffix], equal_nan=True), output.name

    def test_the_cache_returns_what_a_cold_computation_would(self, source: FeatureContext):
        cache = IndicatorCache(max_bytes=32 * 1024 * 1024)
        bound = INDICATORS.bind("bollinger_bands")
        cold = cache.compute(bound, source, symbol="EURUSD", timeframe="1h")
        warm = cache.compute(bound, source, symbol="EURUSD", timeframe="1h")
        assert cache.statistics().hits >= len(bound.definition.outputs)
        for suffix in bound.definition.suffixes():
            assert np.allclose(cold[suffix], warm[suffix], equal_nan=True)


class TestReproducibility:
    def test_the_same_specification_rebuilds_the_same_values(self, source: FeatureContext):
        pipeline = IndicatorPipeline.of(*SET)
        first = pipeline.build(source)
        rebuilt = IndicatorPipeline.of(
            *(INDICATORS.bind(name, **INDICATORS.validate(name, {})) for name in SET)
        ).build(source)
        assert rebuilt.fingerprint == first.fingerprint
        for name in first.names():
            assert np.array_equal(first.frame[name], rebuilt.frame[name], equal_nan=True)

    def test_the_recorded_metadata_is_enough_to_rebuild_the_set(self, source: FeatureContext):
        recorded = json.loads(json.dumps(IndicatorPipeline.of(*SET).describe()))
        rebuilt = IndicatorPipeline.of(
            *((entry["name"], entry["parameters"]) for entry in recorded["metadata"])
        )
        assert rebuilt.fingerprint() == recorded["fingerprint"]
        assert rebuilt.build(source).is_usable


class TestCommandLine:
    def test_list_names_every_indicator(self, invoke):
        payload = json.loads(invoke("--json", "indicators", "list").output)
        assert payload["count"] == len(INDICATORS)
        assert {entry["name"] for entry in payload["indicators"]} == set(INDICATORS.list())

    def test_list_filters_by_category(self, invoke):
        payload = json.loads(invoke("--json", "indicators", "list", "--category", "volume").output)
        assert payload["count"] == payload["categories"]["volume"]

    def test_an_unknown_category_is_reported(self, invoke):
        result = invoke("indicators", "list", "--category", "nonesuch", expect_success=False)
        assert result.exit_code == 1

    def test_search_finds_an_indicator_by_its_description(self, invoke):
        payload = json.loads(invoke("--json", "indicators", "search", "Wilder").output)
        assert "atr" in payload["indicators"]

    def test_inspect_carries_the_whole_contract(self, invoke):
        payload = json.loads(invoke("--json", "indicators", "inspect", "macd").output)
        assert payload["version"] == "1.0.0"
        assert payload["warmup"] == INDICATORS.bind("macd").warmup
        assert [output["name"] for output in payload["outputs"]] == [
            "macd",
            "signal",
            "histogram",
        ]

    def test_inspect_honours_a_parameter_override(self, invoke):
        payload = json.loads(
            invoke("--json", "indicators", "inspect", "sma", "-s", "period=50").output
        )
        assert payload["parameters"]["period"] == 50
        assert payload["warmup"] == 49

    def test_validate_accepts_a_good_parameter_set(self, invoke):
        payload = json.loads(
            invoke("--json", "indicators", "validate", "macd", "-s", "fast=8").output
        )
        assert payload["valid"] is True
        assert payload["parameters"] == {"fast": 8, "slow": 26, "signal": 9, "source": "close"}

    def test_validate_refuses_an_incompatible_combination(self, invoke):
        result = invoke(
            "--json", "indicators", "validate", "macd", "-s", "fast=40", expect_success=False
        )
        assert result.exit_code == 1
        assert json.loads(result.output)["valid"] is False

    def test_run_computes_over_a_real_file(self, invoke, tmp_path: Path):
        path = write_bars(tmp_path / "EURUSD_H1.csv", 400)
        payload = json.loads(
            invoke("--json", "indicators", "run", str(path), "-i", "rsi", "-i", "atr").output
        )
        assert payload["usable"] is True
        assert payload["frame"]["rows"] == 400
        assert {entry["name"] for entry in payload["indicators"]} == {"rsi", "atr"}

    def test_benchmark_reports_a_cold_and_a_warm_pass(self, invoke, tmp_path: Path):
        path = write_bars(tmp_path / "EURUSD_H1.csv", 400)
        payload = json.loads(
            invoke("--json", "indicators", "benchmark", str(path), "--symbol", "EURUSD").output
        )
        assert payload["bars"] == 400
        assert payload["cold_seconds"] > 0
        assert payload["cache"]["hits"] >= payload["columns"]

    def test_run_reports_a_missing_file_rather_than_raising(self, invoke, tmp_path: Path):
        result = invoke("indicators", "run", str(tmp_path / "absent.csv"), expect_success=False)
        assert result.exit_code == 1

    def test_the_human_listing_names_the_conventions(self, invoke):
        output = invoke("indicators", "list").output
        assert "rsi" in output
        assert "indicator(s)" in output

    def test_the_human_listing_of_an_empty_selection_says_so(self, invoke, monkeypatch):
        # Every shipped category has members, so the empty branch is what an
        # operator sees in a deployment that has narrowed the catalogue.
        monkeypatch.setattr(
            indicator_commands, "INDICATORS", IndicatorRegistry(features=FeatureRegistry())
        )
        assert "No indicators" in invoke("indicators", "list", "--category", "volume").output

    def test_the_human_search_reports_a_miss(self, invoke):
        assert "Nothing matches" in invoke("indicators", "search", "zzzznonesuch").output

    def test_the_human_search_reports_a_hit(self, invoke):
        assert "macd" in invoke("indicators", "search", "convergence").output

    def test_the_human_inspection_prints_the_whole_contract(self, invoke):
        output = invoke("indicators", "inspect", "bollinger_bands").output
        for expected in ("bollinger_bands", "parameters", "outputs", "reuses", "percent_b"):
            assert expected in output

    def test_inspecting_an_unknown_indicator_is_reported(self, invoke):
        result = invoke("indicators", "inspect", "nonesuch", expect_success=False)
        assert result.exit_code == 1

    def test_a_malformed_parameter_override_is_reported(self, invoke):
        result = invoke("indicators", "inspect", "sma", "-s", "period", expect_success=False)
        assert result.exit_code == 1

    def test_the_human_validation_marks_what_the_caller_supplied(self, invoke):
        output = invoke("indicators", "validate", "sma", "-s", "period=30").output
        assert "valid" in output
        assert "* period = 30" in output

    def test_the_human_run_prints_the_frame(self, invoke, tmp_path: Path):
        path = write_bars(tmp_path / "EURUSD_H1.csv", 300)
        output = invoke("indicators", "run", str(path), "-i", "rsi").output
        assert "indicator_rsi_14" in output
        assert "warm-up 14" in output

    def test_the_human_benchmark_prints_both_passes(self, invoke, tmp_path: Path):
        path = write_bars(tmp_path / "EURUSD_H1.csv", 300)
        output = invoke("indicators", "benchmark", str(path), "-i", "sma", "-i", "rsi").output
        assert "cold:" in output
        assert "warm:" in output


def describe_every_indicator() -> list[dict[str, Any]]:
    """Return the catalogue's metadata, for the manifest test below."""
    return [INDICATORS.bind(name).metadata() for name in INDICATORS.list()]


class TestManifest:
    def test_the_whole_catalogue_serialises_and_round_trips(self):
        # What a run manifest embeds. A catalogue that cannot be written to JSON
        # cannot be recorded, and a recorded study whose indicators cannot be
        # rebuilt is a number with no provenance.
        payload = json.loads(json.dumps(describe_every_indicator()))
        for entry in payload:
            rebuilt = INDICATORS.bind(entry["name"], **entry["parameters"])
            assert rebuilt.fingerprint() == entry["fingerprint"]
            assert rebuilt.column_names() == tuple(entry["columns"])
