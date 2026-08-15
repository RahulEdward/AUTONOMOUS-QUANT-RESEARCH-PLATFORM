"""End to end: raw vendor files through preparation and into a feature set.

The unit suites check each component against its own contract. This one checks
the joins, because the joins are where a platform of well-tested components goes
wrong: a loader that produces bars the adjuster refuses, an adjusted series the
feature engine cannot read, a roll calendar that names contracts the stitcher
does not hold.

Three passes, each a whole story:

* four quarterly futures contracts written as CSV files, loaded, rolled,
  stitched, adjusted, validated, and featurised;
* an equity file with a split and two dividends, adjusted, reconstructed, and
  compared with what an unadjusted study would have measured;
* the same feature set built three ways - whole, parallel and streamed - and
  proved to agree.

Every series here is dated in the *past*. The loader rejects a bar stamped after
the wall clock, which is a correctness check the platform should not be talked
out of, so the fixtures live where real data lives.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import numpy as np
import pytest

from aqrp.data import DataLoader, LoadOptions
from aqrp.domain.chunks import BarChunk, concatenate, iter_slices
from aqrp.features import (
    FeatureContext,
    FeaturePipeline,
    PipelineOptions,
    validate_frame,
)
from aqrp.instruments import (
    ActionSchedule,
    AdjustmentMethod,
    ContractMonth,
    ContractQuotes,
    CorporateAction,
    CorporateActionType,
    FuturesContract,
    PreparationSpec,
    RollRule,
    RollTrigger,
    build_continuous,
    get_specification,
    prepare_continuous,
    prepare_equity,
    stitch,
    validate_continuous,
)
from aqrp.quality import analyse

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration

Kind = CorporateActionType

#: Delivery year of the futures fixtures. In the past, so the loader's
#: future-timestamp check - which is a real correctness check - is satisfied by
#: data that looks like data rather than by turning the check off.
FIXTURE_YEAR = 2024

#: Where the equity and feature fixtures begin.
FIXTURE_START = "2024-01-02T00:00"


def hourly(count: int, level: float, *, seed: int, start: str = FIXTURE_START) -> BarChunk:
    """Build an hourly series with reproducible pseudo-random prices."""
    stamps = np.arange(
        np.datetime64(start, "ns"),
        np.datetime64(start, "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(seed)
    close = level * (1.0 + np.cumsum(generator.normal(0.0, 0.0015, count)))
    spread = np.abs(generator.normal(0.0, level * 0.0008, count)) + level * 0.0002
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1_000, 50_000, count).astype(float),
    )


def daily_until(contract: FuturesContract, days: int, level: float, *, seed: int) -> BarChunk:
    """Build a contract's own daily history, ending two days after it expires.

    A real vendor supplies each contract from its listing to its last trading
    day, so consecutive contracts overlap for months and the front one stops
    while the back one continues. That shape is what a roll needs, and a fixture
    in which every contract shares one span cannot produce one.
    """
    end = contract.last_trade + timedelta(days=2)
    start = end - timedelta(days=days)
    stamps = np.arange(
        np.datetime64(start.isoformat(), "ns"),
        np.datetime64(end.isoformat(), "ns"),
        np.timedelta64(1, "D"),
    )
    generator = np.random.default_rng(seed)
    close = level * (1.0 + np.cumsum(generator.normal(0.0, 0.004, len(stamps))))
    spread = np.abs(generator.normal(0.0, level * 0.002, len(stamps))) + level * 0.0005
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1_000, 50_000, len(stamps)).astype(float),
    )


def write_csv(path: Path, chunk: BarChunk) -> Path:
    """Write a chunk as an ordinary comma-separated file."""
    lines = ["timestamp,open,high,low,close,volume"]
    lines += [
        ",".join(
            [
                str(chunk.timestamps[row])[:19],
                f"{chunk.open[row]:.5f}",
                f"{chunk.high[row]:.5f}",
                f"{chunk.low[row]:.5f}",
                f"{chunk.close[row]:.5f}",
                f"{chunk.volume[row]:.0f}",
            ]
        )
        for row in range(len(chunk))
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def load(path: Path) -> BarChunk:
    """Load a file back through the platform's own loader."""
    return concatenate(list(DataLoader(LoadOptions()).stream(path)))


class TestContinuousFuturesEndToEnd:
    @staticmethod
    def contracts(tmp_path: Path) -> list[ContractQuotes]:
        """Write four quarterly ES contracts as CSV files and load them back."""
        spec = get_specification("ES")
        quotes: list[ContractQuotes] = []
        for index, month in enumerate((3, 6, 9, 12)):
            contract = spec.contract_for(ContractMonth(FIXTURE_YEAR, month))
            chunk = daily_until(contract, 300, 4000.0 + 30.0 * index, seed=index + 1)
            path = write_csv(tmp_path / f"{contract.symbol}.csv", chunk)
            quotes.append(ContractQuotes(contract, load(path)))
        return quotes

    def test_the_loaded_series_are_sound_before_anything_uses_them(self, tmp_path: Path):
        for entry in self.contracts(tmp_path):
            report = analyse([entry.chunk])
            assert report.is_usable

    def test_a_whole_year_rolls_stitches_adjusts_and_validates(self, tmp_path: Path):
        quotes = self.contracts(tmp_path)
        result = prepare_continuous(
            quotes,
            PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS, offset_days=5)),
        )

        assert result.is_usable
        assert result.validation.is_valid
        assert result.continuous is not None
        series = result.continuous

        assert len(series.calendar) == 3
        assert set(series.symbols()) <= {contract.symbol for contract in series.contracts}
        assert len(series.segments()) == len(series.contracts)
        recovered = result.unadjusted()
        assert len(recovered) == len(series)
        assert np.all(np.isfinite(recovered.close))

    @pytest.mark.parametrize(
        "method",
        [
            AdjustmentMethod.BACKWARD_DIFFERENCE,
            AdjustmentMethod.BACKWARD_RATIO,
            AdjustmentMethod.NONE,
        ],
    )
    def test_every_adjustment_method_produces_a_valid_series(
        self, tmp_path: Path, method: AdjustmentMethod
    ):
        series = build_continuous(
            self.contracts(tmp_path),
            RollRule(trigger=RollTrigger.TRADING_DAYS, method=method),
        )
        assert validate_continuous(series).is_valid
        assert series.method is method

    def test_the_three_methods_disagree_materially_on_returns(self, tmp_path: Path):
        quotes = self.contracts(tmp_path)
        closes = {}
        for method in (
            AdjustmentMethod.BACKWARD_DIFFERENCE,
            AdjustmentMethod.BACKWARD_RATIO,
            AdjustmentMethod.NONE,
        ):
            series = build_continuous(
                quotes, RollRule(trigger=RollTrigger.TRADING_DAYS, method=method)
            )
            closes[method] = series.chunk.close

        # This is the reason the stitch is recorded on the series rather than
        # recomputed: the three answers are all defensible and all different.
        difference = closes[AdjustmentMethod.BACKWARD_DIFFERENCE]
        ratio = closes[AdjustmentMethod.BACKWARD_RATIO]
        unadjusted = closes[AdjustmentMethod.NONE]
        assert not np.allclose(difference, unadjusted)
        assert not np.allclose(ratio, unadjusted)
        assert not np.allclose(difference, ratio)

    def test_a_roll_calendar_can_be_replayed_against_the_same_quotes(self, tmp_path: Path):
        quotes = self.contracts(tmp_path)
        first = build_continuous(quotes, RollRule(trigger=RollTrigger.TRADING_DAYS))
        replayed = stitch(quotes, first.calendar)
        assert np.array_equal(first.chunk.close, replayed.chunk.close)
        assert first.symbols() == replayed.symbols()

    def test_the_continuous_series_feeds_the_feature_engine(self, tmp_path: Path):
        result = prepare_continuous(
            self.contracts(tmp_path),
            PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.TRADING_DAYS)),
        )
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("trend.slope", {"window": 30}),
            ("transform.zscore", {"window": 60}, ("volatility_realised_20",)),
        )
        built = pipeline.build(FeatureContext(chunk=result.chunk))
        assert built.is_usable
        assert built.frame.warmup > 0
        trimmed = built.frame.trimmed()
        assert len(trimmed) > 0
        for name in trimmed.names():
            assert np.all(np.isfinite(trimmed[name])), name


class TestEquityEndToEnd:
    @staticmethod
    def schedule() -> ActionSchedule:
        """A split and two dividends over the fixture's span."""
        return ActionSchedule.of(
            [
                CorporateAction(date(2024, 1, 15), Kind.CASH_DIVIDEND, "ACME", cash_amount=0.42),
                CorporateAction(date(2024, 2, 15), Kind.STOCK_SPLIT, "ACME", terms_new=2.0),
                CorporateAction(date(2024, 3, 10), Kind.CASH_DIVIDEND, "ACME", cash_amount=0.45),
            ]
        )

    def test_a_split_and_two_dividends_adjust_and_reconstruct(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "ACME.csv", hourly(2_000, 100.0, seed=17)))
        result = prepare_equity(loaded, self.schedule())

        assert result.is_usable
        assert len(result.report.audit) == 3
        assert result.report.is_complete
        assert np.allclose(result.unadjusted().close, loaded.close, rtol=1e-9, atol=1e-6)

    def test_the_unadjusted_series_shows_the_split_as_a_return(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "ACME.csv", hourly(2_000, 100.0, seed=17)))
        # Injecting the split into the printed prices is what a vendor file
        # actually looks like, and is what the adjustment has to remove.
        split_at = int(np.searchsorted(loaded.timestamps, np.datetime64("2024-02-15T00:00", "ns")))
        printed = BarChunk.from_arrays(
            loaded.timestamps,
            np.concatenate([loaded.open[:split_at], loaded.open[split_at:] / 2]),
            np.concatenate([loaded.high[:split_at], loaded.high[split_at:] / 2]),
            np.concatenate([loaded.low[:split_at], loaded.low[split_at:] / 2]),
            np.concatenate([loaded.close[:split_at], loaded.close[split_at:] / 2]),
            loaded.volume,
        )

        raw = FeaturePipeline.of("returns.log").build(FeatureContext(chunk=printed))
        assert raw.frame["returns_log_1"][split_at] < -0.5

        adjusted = prepare_equity(printed, self.schedule())
        clean = FeaturePipeline.of("returns.log").build(FeatureContext(chunk=adjusted.chunk))
        assert abs(clean.frame["returns_log_1"][split_at]) < 0.1

    def test_an_incomplete_adjustment_makes_the_result_unusable(self, tmp_path: Path):
        # A dividend whose ex-date precedes every bar cannot be measured.
        loaded = load(write_csv(tmp_path / "ACME.csv", hourly(400, 100.0, seed=3)))
        schedule = ActionSchedule.of(
            [CorporateAction(date(2024, 1, 2), Kind.CASH_DIVIDEND, "ACME", cash_amount=0.42)]
        )
        result = prepare_equity(loaded, schedule)
        assert not result.is_usable
        assert len(result.report.skipped) == 1
        assert "SKIPPED" in "\n".join(result.lines())


class TestFeaturePipelineEndToEnd:
    def test_a_wide_feature_set_builds_and_validates(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "EURUSD.csv", hourly(3_000, 100.0, seed=23)))
        pipeline = FeaturePipeline.of(
            "price.range_position",
            "returns.log",
            ("returns.rolling", {"window": 20}),
            ("volatility.realised", {"window": 20}),
            ("volatility.parkinson", {"window": 20}),
            ("volatility.yang_zhang", {"window": 20}),
            ("momentum.rate_of_change", {"window": 10}),
            ("trend.slope", {"window": 30}),
            ("trend.quality", {"window": 30}),
            "structure.body",
            "structure.gap",
            ("volume.relative", {"window": 20}),
            ("statistical.skewness", {"window": 60}),
            ("statistical.entropy", {"window": 60}),
            ("correlation.autocorrelation", {"window": 60, "lag": 1}),
            "temporal.day_of_week",
            ("labels.forward_return", {"horizon": 5}),
        )
        result = pipeline.build(FeatureContext(chunk=loaded))

        assert result.is_usable
        assert result.frame.leaking() == ("labels_forward_return_5",)
        assert result.frame.to_matrix().shape[1] == len(result.frame.names()) - 1
        assert validate_frame(result.frame.without_labels(), allow_labels=False).is_valid

    def test_the_three_execution_modes_agree(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "EURUSD.csv", hourly(4_000, 100.0, seed=29)))
        specs = (
            "returns.log",
            ("volatility.realised", {"window": 20}),
            ("trend.slope", {"window": 30}),
            ("statistical.zscore", {"window": 60}),
        )
        source = FeatureContext(chunk=loaded)

        whole = FeaturePipeline.of(*specs).build(source).frame
        parallel = (
            FeaturePipeline.of(*specs, options=PipelineOptions(workers=4)).build(source).frame
        )
        pipeline = FeaturePipeline.of(*specs)
        streamed_pieces = list(pipeline.stream(iter_slices(loaded, 512)))

        assert pipeline.unbounded_features == ()
        for name in whole.names():
            assert np.allclose(whole[name], parallel[name], equal_nan=True), name
            streamed = np.concatenate([piece[name] for piece in streamed_pieces])
            start = pipeline.warmup
            assert np.allclose(streamed[start:], whole[name][start:], equal_nan=True), name

    def test_a_recorded_pipeline_rebuilds_bit_identically(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "EURUSD.csv", hourly(1_500, 100.0, seed=31)))
        specs = (
            "returns.log",
            ("volatility.realised", {"window": 14}),
            ("transform.rank", {"window": 60}, ("volatility_realised_14",)),
        )
        first = FeaturePipeline.of(*specs)
        second = FeaturePipeline.of(*specs)
        assert first.fingerprint() == second.fingerprint()

        source = FeatureContext(chunk=loaded)
        left = first.build(source).frame
        right = second.build(source).frame
        for name in left.names():
            assert np.array_equal(left[name], right[name], equal_nan=True), name

    def test_features_over_a_prepared_equity_series_carry_no_split(self, tmp_path: Path):
        loaded = load(write_csv(tmp_path / "ACME.csv", hourly(1_200, 50.0, seed=37)))
        schedule = ActionSchedule.of(
            [CorporateAction(date(2024, 1, 20), Kind.STOCK_SPLIT, "ACME", terms_new=3.0)]
        )
        prepared = prepare_equity(loaded, schedule)
        result = FeaturePipeline.of("returns.log", ("volatility.realised", {"window": 20})).build(
            FeatureContext(chunk=prepared.chunk)
        )

        returns = result.frame["returns_log_1"]
        finite = returns[np.isfinite(returns)]
        # No single bar carries a two-thirds fall, which an uncorrected 3-for-1
        # split would put in the series and in every volatility estimate after it.
        assert float(np.min(finite)) > -0.5
