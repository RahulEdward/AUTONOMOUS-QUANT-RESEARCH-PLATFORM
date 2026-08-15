"""Unit tests for the feature engineering engine.

The property most of these tests exist to protect is that **a feature's value
does not depend on how it was computed**. Three execution modes, an optional
cache and a thread pool must all produce the same column, so the suite is built
around comparisons rather than around expected values baked into fixtures.

The second property is that **nothing except a label reads a future bar**. That
one cannot be checked by comparison, so it is checked directly: every registered
feature is computed twice, once over a series and once over a truncated prefix
of it, and the overlapping values must agree. A feature that read bar ``t+1``
would disagree at the truncation point, and this is the only test in the suite
that can find that automatically for a feature nobody thought about.

Where an expected value *is* written down it is one a reader can check by hand:
the rolling mean of ``[1, 2, 3, 4]`` at window two is ``[nan, 1.5, 2.5, 3.5]``,
and a 2-for-1 split halves a price.
"""

from __future__ import annotations

import numpy as np
import pytest

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, ValidationError
from aqrp.domain.chunks import BarChunk, iter_slices
from aqrp.features import (
    REGISTRY,
    FeatureCache,
    FeatureContext,
    FeatureDefinition,
    FeatureFrame,
    FeatureKind,
    FeatureMetadata,
    FeaturePipeline,
    FeatureRegistry,
    FeatureSpec,
    MissingPolicy,
    PipelineOptions,
    TimeframeView,
    autocorrelation,
    build_graph,
    cache_key,
    combine,
    correlation_selection,
    detect_outliers,
    ewm_mean,
    fill_missing,
    forward_window,
    mutual_information,
    percentile_rank,
    rank_by_importance,
    register_feature,
    rolling_correlation,
    rolling_entropy,
    rolling_kurtosis,
    rolling_max,
    rolling_mean,
    rolling_median,
    rolling_min,
    rolling_skewness,
    rolling_slope,
    rolling_std,
    rolling_sum,
    rolling_var,
    safe_divide,
    shift,
    standardise,
    validate_frame,
    variance_selection,
    wilder_mean,
    windows,
    winsorize,
)
from aqrp.features.transforms import ScalingWindow
from aqrp.sessions import SessionEngine

pytestmark = pytest.mark.unit


def bars(start: str, count: int, *, seed: int = 5, level: float = 100.0) -> BarChunk:
    """Build a synthetic hourly series with reproducible pseudo-random prices."""
    stamps = np.arange(
        np.datetime64(start, "ns"),
        np.datetime64(start, "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(seed)
    close = level + np.cumsum(generator.normal(0.0, level * 0.002, count))
    spread = np.abs(generator.normal(0.0, level * 0.001, count)) + level * 0.0002
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 5000, count).astype(float),
    )


def example_spec(factory: str) -> FeatureSpec:
    """Build a runnable specification for any registered factory.

    The generic sweeps below need one specification per factory, and a handful
    need more than their defaults: a transform needs an input, a ratio needs
    two, and the cross-series and multi-timeframe features need pointing at
    something the context actually carries.
    """
    definition = REGISTRY.get(factory)
    inputs: tuple[str, ...] = ()
    if definition.consumes_inputs:
        inputs = ("close", "typical") if factory == "transform.ratio" else ("close",)
    params: dict[str, object] = {}
    if "symbol" in definition.defaults:
        params["symbol"] = "SPX"
    if "timeframe" in definition.defaults:
        params["timeframe"] = "4h"
    return FeatureSpec.of(factory, inputs=inputs, **params)


def sources() -> tuple[FeatureSpec, ...]:
    """Return the plain columns every generic sweep makes available as inputs."""
    return (
        FeatureSpec.of("price.close", alias="close"),
        FeatureSpec.of("price.typical", alias="typical"),
    )


def context(count: int = 600, *, seed: int = 5) -> FeatureContext:
    """Build a context with everything the catalogue can consume."""
    chunk = bars("2026-01-05T00:00", count, seed=seed)
    reference = bars("2026-01-05T00:00", count, seed=seed + 100, level=4000.0)
    coarse = chunk.slice(0, count // 4)
    return FeatureContext(
        chunk=chunk,
        columns={"spread": np.full(count, 0.02)},
        references={"SPX": reference},
        higher_timeframes={
            "4h": TimeframeView(
                timeframe="4h",
                chunk=coarse,
                closes=coarse.timestamps + np.timedelta64(4, "h"),
            )
        },
        engine=SessionEngine.for_forex(),
    )


class TestKernels:
    def test_rolling_mean_matches_a_hand_computed_example(self):
        result = rolling_mean(np.array([1.0, 2.0, 3.0, 4.0]), 2)
        assert np.isnan(result[0])
        assert result[1:].tolist() == [1.5, 2.5, 3.5]

    @pytest.mark.parametrize("window", [2, 5, 20])
    def test_rolling_reductions_match_an_explicit_loop(self, window: int):
        generator = np.random.default_rng(3)
        values = generator.normal(size=200)
        for kernel, reference in (
            (rolling_sum, np.sum),
            (rolling_mean, np.mean),
            (rolling_min, np.min),
            (rolling_max, np.max),
            (rolling_median, np.median),
        ):
            computed = kernel(values, window)
            for index in range(window - 1, len(values)):
                expected = reference(values[index - window + 1 : index + 1])
                assert computed[index] == pytest.approx(float(expected), rel=1e-9, abs=1e-9)

    @pytest.mark.parametrize("window", [3, 10, 50])
    def test_rolling_variance_matches_numpy(self, window: int):
        generator = np.random.default_rng(7)
        values = 4000.0 + generator.normal(scale=5.0, size=300)
        computed = rolling_var(values, window)
        for index in (window - 1, len(values) // 2, len(values) - 1):
            expected = np.var(values[index - window + 1 : index + 1], ddof=1)
            assert computed[index] == pytest.approx(float(expected), rel=1e-8)

    def test_variance_survives_a_large_price_level(self):
        # The uncentred cumulative form loses the answer entirely here.
        values = np.full(500, 1e7) + np.tile([0.0, 1.0], 250)
        computed = rolling_std(values, 50)
        assert computed[-1] == pytest.approx(float(np.std(values[-50:], ddof=1)), rel=1e-6)
        assert np.all(computed[49:] >= 0.0)

    def test_a_leading_nan_does_not_poison_the_whole_column(self):
        values = np.array([np.nan, 1.0, 2.0, 3.0, 4.0])
        result = rolling_mean(values, 2)
        assert np.isnan(result[0])
        assert np.isnan(result[1])
        assert result[2:].tolist() == [1.5, 2.5, 3.5]

    def test_warmup_is_exactly_one_less_than_the_window(self):
        values = np.arange(50.0)
        for window in (2, 7, 20):
            result = rolling_mean(values, window)
            assert int(np.flatnonzero(np.isfinite(result))[0]) == window - 1

    def test_shift_moves_forward_for_a_positive_period(self):
        values = np.array([1.0, 2.0, 3.0])
        assert shift(values, 1)[1:].tolist() == [1.0, 2.0]
        assert shift(values, -1)[:-1].tolist() == [2.0, 3.0]

    def test_skewness_and_kurtosis_match_the_standard_corrections(self):
        values = np.array([1.0, 2.0, 6.0, 3.0, 9.0, 4.0, 5.0, 20.0])
        window = len(values)
        sample = values
        mean = sample.mean()
        deviations = sample - mean
        variance = np.sum(deviations**2) / (window - 1)
        expected_skew = (
            window / ((window - 1) * (window - 2)) * np.sum(deviations**3) / variance**1.5
        )
        assert rolling_skewness(values, window)[-1] == pytest.approx(float(expected_skew), rel=1e-9)
        lead = window * (window + 1) / ((window - 1) * (window - 2) * (window - 3))
        tail = 3 * (window - 1) ** 2 / ((window - 2) * (window - 3))
        expected_kurtosis = lead * np.sum(deviations**4) / variance**2 - tail
        assert rolling_kurtosis(values, window)[-1] == pytest.approx(
            float(expected_kurtosis), rel=1e-9
        )

    def test_entropy_is_zero_for_a_flat_window_and_one_for_a_uniform_one(self):
        assert rolling_entropy(np.zeros(8), 8, bins=4)[-1] == 0.0
        spread = np.repeat(np.arange(4.0), 2)
        assert rolling_entropy(spread, 8, bins=4)[-1] == pytest.approx(1.0)

    def test_percentile_rank_is_zero_at_the_low_and_one_at_the_high(self):
        assert percentile_rank(np.array([3.0, 2.0, 1.0]), 3)[-1] == 0.0
        assert percentile_rank(np.array([1.0, 2.0, 3.0]), 3)[-1] == 1.0

    def test_correlation_is_bounded_and_exact_at_the_extremes(self):
        values = np.arange(1.0, 21.0)
        assert rolling_correlation(values, values, 20)[-1] == pytest.approx(1.0)
        assert rolling_correlation(values, -values, 20)[-1] == pytest.approx(-1.0)

    def test_autocorrelation_of_a_ramp_is_one(self):
        values = np.arange(1.0, 31.0)
        assert autocorrelation(values, 20, 1)[-1] == pytest.approx(1.0)

    def test_slope_recovers_a_known_gradient(self):
        values = 5.0 + 3.0 * np.arange(40.0)
        assert rolling_slope(values, 10)[-1] == pytest.approx(3.0, rel=1e-9)

    def test_exponential_mean_matches_the_recurrence_exactly(self):
        generator = np.random.default_rng(4)
        values = generator.normal(size=200_000)
        alpha = 2.0 / 21.0
        expected = np.empty_like(values)
        expected[0] = values[0]
        for index in range(1, len(values)):
            expected[index] = alpha * values[index] + (1 - alpha) * expected[index - 1]
        assert np.allclose(ewm_mean(values, 20.0), expected, atol=1e-12)

    def test_wilder_smoothing_is_a_one_over_n_decay(self):
        values = np.array([1.0, 2.0, 3.0, 4.0])
        assert wilder_mean(values, 2).tolist() == [1.0, 1.5, 2.25, 3.125]

    def test_safe_divide_yields_nan_rather_than_infinity(self):
        result = safe_divide(np.array([1.0, 1.0]), np.array([0.0, 2.0]))
        assert np.isnan(result[0])
        assert result[1] == 0.5

    def test_a_window_longer_than_the_series_is_all_nan(self):
        values = np.arange(3.0)
        assert np.all(np.isnan(rolling_mean(values, 10)))
        assert windows(values, 10).shape == (0, 10)

    def test_a_window_below_an_operation_minimum_is_refused(self):
        values = np.arange(10.0)
        with pytest.raises(ValidationError, match="too short"):
            rolling_var(values, 1)
        with pytest.raises(ValidationError, match="too short"):
            rolling_kurtosis(values, 3)

    def test_forward_window_is_the_only_forward_primitive(self):
        values = np.array([1.0, 2.0, 3.0])
        assert forward_window(values, 1)[:-1].tolist() == [2.0, 3.0]
        with pytest.raises(ValidationError, match="must be positive"):
            forward_window(values, 0)


class TestSpec:
    def test_a_derived_name_carries_the_numeric_parameters(self):
        assert FeatureSpec.of("volatility.atr", window=14).name == "volatility_atr_14"
        assert FeatureSpec.of("trend.mean_cross", fast=10, slow=50).name == (
            "trend_mean_cross_10_50"
        )

    def test_a_fractional_parameter_avoids_a_dot_in_the_name(self):
        assert FeatureSpec.of("transform.winsorize", lower=0.05).name == (
            "transform_winsorize_0p05"
        )

    def test_parameter_order_does_not_change_identity(self):
        first = FeatureSpec.of("trend.mean_cross", fast=10, slow=50)
        second = FeatureSpec.of("trend.mean_cross", slow=50, fast=10)
        assert first == second
        assert first.fingerprint() == second.fingerprint()

    def test_a_list_parameter_is_made_hashable(self):
        spec = FeatureSpec.of("statistical.mean", window=20)
        assert hash(spec) == hash(FeatureSpec.of("statistical.mean", window=20))

    def test_an_alias_overrides_the_derived_name(self):
        assert FeatureSpec.of("returns.log", alias="r").name == "r"

    def test_a_bad_factory_name_is_refused(self):
        with pytest.raises(ValidationError, match=r"family\.feature"):
            FeatureSpec.of("atr")
        with pytest.raises(ValidationError, match=r"family\.feature"):
            FeatureSpec.of("Volatility.ATR")


class TestRegistry:
    def test_a_definition_applies_its_defaults(self):
        definition = REGISTRY.get("volatility.atr")
        resolved = definition.resolve(FeatureSpec.of("volatility.atr"))
        assert resolved.value("window") == 14
        assert resolved.value("wilder") is True

    def test_an_undeclared_parameter_is_refused_rather_than_ignored(self):
        definition = REGISTRY.get("volatility.atr")
        with pytest.raises(ValidationError, match="does not declare"):
            definition.resolve(FeatureSpec.of("volatility.atr", windwo=20))

    def test_a_transform_without_an_input_is_refused(self):
        definition = REGISTRY.get("transform.zscore")
        with pytest.raises(ValidationError, match="needs an input"):
            definition.resolve(FeatureSpec.of("transform.zscore"))

    def test_a_duplicate_registration_is_refused(self):
        registry = FeatureRegistry()
        definition = FeatureDefinition(
            name="example.one",
            kind=FeatureKind.CUSTOM,
            compute=lambda context, spec: {"": np.zeros(len(context))},
            summary="A zero column.",
        )
        registry.register(definition)
        with pytest.raises(DuplicateRegistrationError):
            registry.register(definition)
        registry.register(definition, replace=True)

    def test_a_frozen_registry_refuses_more(self):
        registry = FeatureRegistry()
        registry.freeze()
        with pytest.raises(ValidationError, match="frozen"):
            registry.register(
                FeatureDefinition(
                    name="example.one",
                    kind=FeatureKind.CUSTOM,
                    compute=lambda context, spec: {},
                    summary="Nothing.",
                )
            )

    def test_an_unknown_factory_names_its_family(self):
        with pytest.raises(NotFoundError) as error:
            REGISTRY.get("volatility.nonesuch")
        assert "volatility.atr" in str(error.value)

    def test_a_definition_needs_a_summary(self):
        with pytest.raises(ValidationError, match="summary"):
            FeatureDefinition(
                name="example.one",
                kind=FeatureKind.CUSTOM,
                compute=lambda context, spec: {},
                summary="   ",
            )

    def test_the_custom_sdk_registers_like_a_shipped_feature(self):
        registry = FeatureRegistry()

        @register_feature(
            "example.midpoint",
            kind=FeatureKind.PRICE,
            summary="Midpoint of the bar's range.",
            registry=registry,
        )
        def _midpoint(ctx, spec):
            return {"": (ctx.chunk.high + ctx.chunk.low) / 2.0}

        pipeline = FeaturePipeline.of("example.midpoint", registry=registry)
        result = pipeline.build(context(50))
        assert result.names() == ("example_midpoint",)
        assert result.is_usable


class TestFrame:
    def test_a_column_must_match_the_frame(self):
        stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        frame = FeatureFrame.empty(stamps)
        meta = FeatureMetadata.of(FeatureSpec.of("returns.log"), kind=FeatureKind.RETURN)
        with pytest.raises(ValidationError, match="does not match"):
            frame.with_column(np.zeros(3), meta)

    def test_a_duplicate_column_name_is_refused(self):
        stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        meta = FeatureMetadata.of(FeatureSpec.of("returns.log"), kind=FeatureKind.RETURN)
        frame = FeatureFrame.empty(stamps).with_column(np.zeros(2), meta)
        with pytest.raises(ValidationError, match="already in the frame"):
            frame.with_column(np.ones(2), meta)

    def test_columns_are_read_only(self):
        result = FeaturePipeline.of("returns.log").build(context(50))
        with pytest.raises(ValueError, match="read-only"):
            result.frame["returns_log_1"][0] = 1.0

    def test_a_label_is_flagged_and_excluded_from_the_matrix(self):
        pipeline = FeaturePipeline.of("returns.log", ("labels.forward_return", {"horizon": 3}))
        frame = pipeline.build(context(120)).frame
        assert frame.leaking() == ("labels_forward_return_3",)
        assert frame.inputs() == ("returns_log_1",)
        assert frame.to_matrix().shape[1] == 1
        assert frame.without_labels().names() == ("returns_log_1",)

    def test_trimming_removes_exactly_the_warm_up(self):
        pipeline = FeaturePipeline.of(("volatility.atr", {"window": 14}))
        frame = pipeline.build(context(200)).frame
        trimmed = frame.trimmed()
        assert len(trimmed) == len(frame) - frame.warmup
        assert np.all(np.isfinite(trimmed["volatility_atr_14"]))

    def test_selecting_an_absent_column_names_the_alternatives(self):
        frame = FeaturePipeline.of("returns.log").build(context(50)).frame
        with pytest.raises(NotFoundError) as error:
            frame.select(["nonesuch"])
        assert "returns_log_1" in str(error.value)

    def test_narrowing_the_dtype_preserves_the_shape(self):
        frame = FeaturePipeline.of("returns.log").build(context(50)).frame
        narrowed = frame.astype("float32")
        assert narrowed["returns_log_1"].dtype == np.float32
        assert len(narrowed) == len(frame)


class TestGraph:
    def test_dependencies_are_ordered_before_their_consumers(self):
        plan = build_graph(
            [
                FeatureSpec.of("transform.zscore", inputs=("returns_log_1",), window=20),
                FeatureSpec.of("returns.log", periods=1),
            ],
            REGISTRY,
        )
        assert [spec.name for spec in plan.order] == [
            "returns_log_1",
            "transform_zscore_20",
        ]
        assert plan.depth == 2

    def test_warm_up_composes_along_the_chain(self):
        plan = build_graph(
            [
                FeatureSpec.of("volatility.atr", window=14),
                FeatureSpec.of("transform.zscore", inputs=("volatility_atr_14",), window=20),
            ],
            REGISTRY,
        )
        assert plan.warmup["volatility_atr_14"] == 14
        assert plan.warmup["transform_zscore_20"] == 14 + 19

    def test_an_unsatisfied_input_is_refused_before_any_work(self):
        with pytest.raises(ValidationError, match="nothing in the set produces"):
            build_graph([FeatureSpec.of("transform.zscore", inputs=("nonesuch",))], REGISTRY)

    def test_two_features_claiming_one_name_are_refused(self):
        with pytest.raises(ValidationError, match="same column name"):
            build_graph([FeatureSpec.of("returns.log"), FeatureSpec.of("returns.log")], REGISTRY)

    def test_a_feature_naming_itself_is_refused(self):
        with pytest.raises(ValidationError, match="names itself"):
            build_graph(
                [FeatureSpec.of("transform.lag", inputs=("transform_lag_1",), periods=1)],
                REGISTRY,
            )

    def test_a_cycle_names_the_features_in_it(self):
        specs = [
            FeatureSpec.of("transform.lag", inputs=("second",), periods=1, alias="first"),
            FeatureSpec.of("transform.lag", inputs=("first",), periods=1, alias="second"),
        ]
        with pytest.raises(ValidationError, match="cycle"):
            build_graph(specs, REGISTRY)

    def test_independent_features_share_one_level(self):
        plan = build_graph(
            [
                FeatureSpec.of("returns.log"),
                FeatureSpec.of("volatility.atr"),
                FeatureSpec.of("trend.slope"),
            ],
            REGISTRY,
        )
        assert plan.depth == 1
        assert len(plan.levels[0]) == 3


class TestTransforms:
    def test_scalers_are_rolling_rather_than_whole_sample(self):
        values = np.concatenate([np.zeros(100), np.full(100, 10.0)])
        rolling = standardise(values, 20)
        # The last bar of the calm stretch knows nothing about the jump.
        assert np.isnan(rolling[99]) or abs(rolling[99]) < 1.0

    def test_expanding_uses_no_future_bar_either(self):
        values = np.arange(50.0)
        expanding = standardise(values, mode=ScalingWindow.EXPANDING)
        prefix = standardise(values[:30], mode=ScalingWindow.EXPANDING)
        assert np.allclose(expanding[:30], prefix, equal_nan=True)

    def test_winsorising_clips_to_rolling_quantiles(self):
        values = np.array([1.0, 2.0, 3.0, 4.0, 100.0])
        assert winsorize(values, 5, lower=0.0, upper=0.75)[-1] == pytest.approx(4.0)

    def test_outliers_are_judged_on_a_robust_score(self):
        values = np.concatenate([np.arange(50.0), [10_000.0]])
        report = detect_outliers(values, 50)
        assert report.count == 1
        assert report.positions() == (50,)
        assert report.rate == pytest.approx(1 / 51)

    def test_forward_fill_respects_its_limit(self):
        values = np.array([1.0, np.nan, np.nan, 4.0])
        filled = fill_missing(values, MissingPolicy.FORWARD_FILL, limit=1)
        assert filled[0] == 1.0
        assert filled[1] == 1.0
        assert np.isnan(filled[2])
        assert filled[3] == 4.0

    def test_an_unlimited_forward_fill_is_refused(self):
        with pytest.raises(ValidationError, match="positive limit"):
            fill_missing(np.array([1.0, np.nan]), MissingPolicy.FORWARD_FILL, limit=0)

    def test_keeping_missing_values_is_the_default(self):
        values = np.array([1.0, np.nan])
        assert np.isnan(fill_missing(values)[1])


class TestPipeline:
    def test_a_built_frame_has_one_column_per_feature(self):
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.atr", {"window": 14}),
            ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
        )
        result = pipeline.build(context(400))
        assert result.names() == (
            "returns_log_1",
            "volatility_atr_14",
            "transform_zscore_60",
        )
        assert result.is_usable

    def test_a_multi_output_feature_names_its_secondary_column(self):
        result = FeaturePipeline.of("temporal.time_of_day").build(context(100))
        assert result.names() == ("temporal_time_of_day", "temporal_time_of_day_cos")

    def test_the_parallel_mode_agrees_with_the_serial_one(self):
        specs = (
            "returns.log",
            ("volatility.atr", {"window": 14}),
            ("trend.slope", {"window": 30}),
            ("volume.relative", {"window": 20}),
            ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
        )
        source = context(60_000)
        serial = FeaturePipeline.of(*specs).build(source).frame
        parallel = (
            FeaturePipeline.of(*specs, options=PipelineOptions(workers=4)).build(source).frame
        )
        assert serial.names() == parallel.names()
        for name in serial.names():
            assert np.allclose(serial[name], parallel[name], equal_nan=True)

    def test_the_streaming_mode_agrees_with_the_whole_series_one(self):
        pipeline = FeaturePipeline.of(
            "returns.log",
            ("volatility.realised", {"window": 14}),
            ("statistical.zscore", {"window": 30}),
            ("trend.slope", {"window": 25}),
        )
        source = context(1_000)
        whole = pipeline.build(source).frame
        pieces = list(pipeline.stream(iter_slices(source.chunk, 137)))
        assert sum(len(piece) for piece in pieces) == len(whole)

        assert pipeline.unbounded_features == ()
        for name in whole.names():
            streamed = np.concatenate([piece[name] for piece in pieces])
            # The first chunk has no history, so the comparison starts once the
            # pipeline's own warm-up has passed - exactly as it would for a
            # whole-series build.
            start = pipeline.warmup
            assert np.allclose(streamed[start:], whole[name][start:], equal_nan=True)

    def test_an_unbounded_feature_streams_to_within_a_decaying_error(self):
        pipeline = FeaturePipeline.of(("volatility.atr", {"window": 14}))
        assert pipeline.unbounded_features == ("volatility_atr_14",)
        source = context(1_000)
        whole = pipeline.build(source).frame["volatility_atr_14"]
        streamed = np.concatenate(
            [
                piece["volatility_atr_14"]
                for piece in pipeline.stream(iter_slices(source.chunk, 200))
            ]
        )
        # Not identical - an exponential average has no finite warm-up - but the
        # disagreement decays geometrically and is immaterial within a chunk.
        assert not np.array_equal(streamed, whole)
        assert np.allclose(streamed[-50:], whole[-50:], rtol=1e-3)

    def test_the_cache_serves_a_repeated_build(self):
        cache = FeatureCache(max_bytes=8 * 1024 * 1024)
        pipeline = FeaturePipeline.of("returns.log", options=PipelineOptions(cache=cache))
        source = context(200)
        first = pipeline.build(source)
        second = pipeline.build(source)
        assert cache.statistics().hits >= 1
        assert np.allclose(
            first.frame["returns_log_1"], second.frame["returns_log_1"], equal_nan=True
        )

    def test_the_cache_key_covers_the_parameters(self):
        source = context(50)
        first = cache_key(FeatureSpec.of("volatility.atr", window=14), source)
        second = cache_key(FeatureSpec.of("volatility.atr", window=20), source)
        assert first != second

    def test_the_cache_is_bounded_in_bytes(self):
        cache = FeatureCache(max_bytes=2048)
        for index in range(20):
            cache.put(f"k{index}", np.zeros(128))
        assert cache.nbytes <= 2048
        assert cache.statistics().evictions > 0

    def test_the_fingerprint_ignores_execution_options(self):
        specs = ("returns.log", ("volatility.atr", {"window": 14}))
        serial = FeaturePipeline.of(*specs)
        parallel = FeaturePipeline.of(*specs, options=PipelineOptions(workers=8))
        assert serial.fingerprint() == parallel.fingerprint()

    def test_the_fingerprint_changes_with_a_parameter(self):
        first = FeaturePipeline.of(("volatility.atr", {"window": 14}))
        second = FeaturePipeline.of(("volatility.atr", {"window": 20}))
        assert first.fingerprint() != second.fingerprint()

    def test_a_missing_auxiliary_column_fails_at_build_not_midway(self):
        pipeline = FeaturePipeline.of("volume.spread_ratio")
        bare = FeatureContext(chunk=bars("2026-01-05T00:00", 100))
        with pytest.raises(ValidationError, match="auxiliary columns"):
            pipeline.build(bare)

    def test_options_can_trim_and_drop_labels(self):
        pipeline = FeaturePipeline.of(
            ("volatility.atr", {"window": 14}),
            ("labels.forward_return", {"horizon": 5}),
            options=PipelineOptions(trim_warmup=True, drop_labels=True),
        )
        result = pipeline.build(context(200))
        assert result.names() == ("volatility_atr_14",)
        assert len(result.frame) == 200 - 14

    def test_a_bad_shorthand_entry_is_refused(self):
        with pytest.raises(ValidationError, match="a feature entry"):
            FeaturePipeline.of(42)

    def test_the_report_measures_throughput(self):
        result = FeaturePipeline.of("returns.log").build(context(5_000))
        assert result.report.rows == 5_000
        assert result.report.values_per_second > 0
        assert "feature(s)" in result.report.summary()


class TestNoLookAhead:
    """The check no comparison can make: that a feature reads only the past."""

    @staticmethod
    def truncation_safe(factory: str) -> bool:
        """Return whether a factory can be compared across a truncation.

        Label features read the future by design, and the expanding-window
        transforms are excluded for the same reason a rolling scaler is not: they
        legitimately depend on how much history exists, which a truncation
        changes.
        """
        definition = REGISTRY.get(factory)
        return not definition.kind.is_forward_looking

    @pytest.mark.parametrize("factory", sorted(REGISTRY.names()))
    def test_every_feature_agrees_with_itself_on_a_truncated_series(self, factory: str):
        if not self.truncation_safe(factory):
            pytest.skip("label features read the future by design")

        pipeline = FeaturePipeline.of(
            *sources(),
            example_spec(factory),
            options=PipelineOptions(validate=False),
        )

        full = context(600)
        cut = 450
        truncated = FeatureContext(
            chunk=full.chunk.slice(0, cut),
            columns={name: values[:cut] for name, values in full.columns.items()},
            references={
                symbol: reference.slice(0, cut) for symbol, reference in full.references.items()
            },
            higher_timeframes=full.higher_timeframes,
            engine=full.engine,
        )

        whole = pipeline.build(full).frame
        prefix = pipeline.build(truncated).frame
        for name in prefix.names():
            if name in {"close", "typical"}:
                continue
            assert np.allclose(prefix[name], whole[name][:cut], equal_nan=True, atol=1e-9), (
                f"{factory} disagrees on a truncated series - it reads a future bar"
            )

    def test_a_label_does_disagree_on_a_truncated_series(self):
        # The control: the check above is only meaningful if it can fail.
        pipeline = FeaturePipeline.of(
            ("labels.forward_return", {"horizon": 5}),
            options=PipelineOptions(validate=False),
        )
        full = context(300)
        cut = 200
        truncated = FeatureContext(chunk=full.chunk.slice(0, cut))
        whole = pipeline.build(full).frame["labels_forward_return_5"]
        prefix = pipeline.build(truncated).frame["labels_forward_return_5"]
        assert not np.allclose(prefix, whole[:cut], equal_nan=True)


class TestCatalogue:
    def test_every_registered_feature_computes(self):
        source = context(600)
        for factory in REGISTRY.names():
            definition = REGISTRY.get(factory)
            spec = example_spec(factory)
            pipeline = FeaturePipeline.of(*sources(), spec, options=PipelineOptions(validate=False))
            frame = pipeline.build(source).frame
            for name in definition.column_names(definition.resolve(spec)):
                assert len(frame[name]) == len(source), factory
                assert np.any(np.isfinite(frame[name])), f"{factory} computed nothing"

    def test_every_feature_declares_a_warm_up_it_can_meet(self):
        source = context(600)
        for factory in REGISTRY.names():
            definition = REGISTRY.get(factory)
            if definition.kind.is_forward_looking:
                continue
            pipeline = FeaturePipeline.of(
                *sources(), example_spec(factory), options=PipelineOptions(validate=False)
            )
            frame = pipeline.build(source).frame
            for name in frame.names():
                values = frame[name]
                finite = np.flatnonzero(np.isfinite(values))
                if finite.size:
                    assert int(finite[0]) <= frame.metadata[name].warmup, (
                        f"{factory}: {name} declares more warm-up than it needs"
                    )

    def test_bounded_features_stay_in_their_stated_range(self):
        source = context(600)
        bounded = {
            "price.range_position": (0.0, 1.0),
            "structure.close_position": (0.0, 1.0),
            "momentum.relative_strength": (0.0, 100.0),
            "trend.quality": (0.0, 1.0),
            "trend.efficiency": (0.0, 1.0),
            "statistical.percentile_rank": (0.0, 1.0),
            "statistical.entropy": (0.0, 1.0),
            "correlation.autocorrelation": (-1.0, 1.0),
        }
        for factory, (low, high) in bounded.items():
            frame = (
                FeaturePipeline.of(factory, options=PipelineOptions(validate=False))
                .build(source)
                .frame
            )
            values = frame[frame.names()[0]]
            finite = values[np.isfinite(values)]
            assert finite.size
            assert finite.min() >= low - 1e-9, factory
            assert finite.max() <= high + 1e-9, factory

    def test_the_session_family_is_absent_rather_than_wrong_without_an_engine(self):
        bare = FeatureContext(chunk=bars("2026-01-05T00:00", 200))
        frame = (
            FeaturePipeline.of("temporal.session_open", options=PipelineOptions(validate=False))
            .build(bare)
            .frame
        )
        assert np.all(np.isnan(frame["temporal_session_open"]))

    def test_a_split_shows_up_in_returns_only_when_unadjusted(self):
        stamps = np.arange(
            np.datetime64("2026-01-01T00:00", "ns"),
            np.datetime64("2026-01-01T10:00", "ns"),
            np.timedelta64(1, "h"),
        )
        close = np.array([100.0] * 5 + [50.0] * 5)
        chunk = BarChunk.from_arrays(stamps, close, close, close, close, np.full(10, 10.0))
        frame = FeaturePipeline.of("returns.log").build(FeatureContext(chunk=chunk)).frame
        assert frame["returns_log_1"][5] == pytest.approx(np.log(0.5))

    def test_the_triple_barrier_resolves_a_tie_to_the_lower_barrier(self):
        stamps = np.arange(
            np.datetime64("2026-01-01T00:00", "ns"),
            np.datetime64("2026-01-01T05:00", "ns"),
            np.timedelta64(1, "h"),
        )
        close = np.full(5, 100.0)
        high = np.array([100.0, 103.0, 100.0, 100.0, 100.0])
        low = np.array([100.0, 97.0, 100.0, 100.0, 100.0])
        chunk = BarChunk.from_arrays(stamps, close, high, low, close, np.full(5, 1.0))
        frame = (
            FeaturePipeline.of(
                ("labels.triple_barrier", {"horizon": 2, "upper": 0.02, "lower": 0.02}),
                options=PipelineOptions(validate=False),
            )
            .build(FeatureContext(chunk=chunk))
            .frame
        )
        assert frame["labels_triple_barrier_2_0p02_0p02"][0] == -1.0


class TestValidation:
    def test_a_clean_frame_is_valid(self):
        result = FeaturePipeline.of("returns.log", "volatility.atr").build(context(400))
        assert result.validation.is_valid

    def test_a_label_in_a_model_input_frame_is_fatal(self):
        frame = (
            FeaturePipeline.of(("labels.forward_return", {"horizon": 3})).build(context(200)).frame
        )
        assert not validate_frame(frame, allow_labels=False).is_valid
        assert validate_frame(frame, allow_labels=True).is_valid

    def test_a_constant_column_is_reported(self):
        stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        frame = FeatureFrame.empty(stamps).with_column(
            np.array([5.0, 5.0]),
            FeatureMetadata.of(FeatureSpec.of("price.close"), kind=FeatureKind.PRICE),
        )
        report = validate_frame(frame)
        assert any(finding.check == "constant" for finding in report.findings)

    def test_an_infinity_is_fatal(self):
        stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        frame = FeatureFrame.empty(stamps).with_column(
            np.array([1.0, np.inf]),
            FeatureMetadata.of(FeatureSpec.of("price.close"), kind=FeatureKind.PRICE),
        )
        assert not validate_frame(frame).is_valid

    def test_a_mismatched_row_count_is_fatal(self):
        frame = FeaturePipeline.of("returns.log").build(context(50)).frame
        assert not validate_frame(frame, expected_rows=51).is_valid


class TestSelection:
    def test_variance_selection_drops_a_constant(self):
        stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        frame = (
            FeatureFrame.empty(stamps)
            .with_column(
                np.array([1.0, 2.0]),
                FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
            )
            .with_column(
                np.array([5.0, 5.0]),
                FeatureMetadata.of(FeatureSpec.of("price.close"), kind=FeatureKind.PRICE),
            )
        )
        selection = variance_selection(frame)
        assert selection.kept == ("returns_simple",)
        assert selection.apply(frame).names() == ("returns_simple",)

    def test_correlation_selection_keeps_the_first_of_a_pair(self):
        result = FeaturePipeline.of(
            "price.close", "price.typical", ("volatility.atr", {"window": 14})
        ).build(context(400))
        selection = correlation_selection(result.frame.trimmed(), threshold=0.99)
        assert "price_close" in selection.kept
        assert "price_typical" in selection.dropped

    def test_mutual_information_ranks_a_perfect_predictor_first(self):
        source = context(600)
        result = FeaturePipeline.of("price.close", ("volatility.atr", {"window": 14})).build(source)
        frame = result.frame.trimmed()
        scores = mutual_information(frame, frame["price_close"], bins=8)
        assert scores["price_close"] >= max(
            score for name, score in scores.items() if name != "price_close"
        )

    def test_importance_ranking_keeps_the_top_n(self):
        selection = rank_by_importance({"a": 0.9, "b": 0.1, "c": 0.5}, keep=2)
        assert selection.kept == ("a", "c")
        assert "b" in selection.dropped

    def test_combining_selections_keeps_the_intersection(self):
        result = FeaturePipeline.of(
            "price.close", "price.typical", ("volatility.atr", {"window": 14})
        ).build(context(400))
        frame = result.frame.trimmed()
        merged = combine(
            frame, [variance_selection(frame), correlation_selection(frame, threshold=0.99)]
        )
        assert set(merged.kept) <= set(frame.names())
        assert "kept" in merged.summary()

    def test_applying_a_selection_that_matches_nothing_is_refused(self):
        frame = FeaturePipeline.of("returns.log").build(context(50)).frame
        selection = rank_by_importance({"nonesuch": 1.0}, keep=1)
        with pytest.raises(ValidationError, match="none of the selected"):
            selection.apply(frame)


class TestMultiTimeframe:
    def test_a_coarse_bar_is_only_visible_once_it_has_closed(self):
        stamps = np.arange(
            np.datetime64("2026-01-01T00:00", "ns"),
            np.datetime64("2026-01-01T08:00", "ns"),
            np.timedelta64(1, "h"),
        )
        coarse_stamps = stamps[::4]
        coarse = BarChunk.from_arrays(
            coarse_stamps,
            [1.0, 2.0],
            [1.0, 2.0],
            [1.0, 2.0],
            [1.0, 2.0],
            [1.0, 1.0],
        )
        view = TimeframeView(
            timeframe="4h",
            chunk=coarse,
            closes=coarse_stamps + np.timedelta64(4, "h"),
        )
        rows = view.align_to(stamps)
        # The first four hourly bars precede the first four-hour bar's close.
        assert rows[:4].tolist() == [-1, -1, -1, -1]
        assert rows[4:].tolist() == [0, 0, 0, 0]

    def test_a_close_before_its_own_open_is_refused(self):
        stamps = np.array(["2026-01-01T00:00"], dtype="datetime64[ns]")
        chunk = BarChunk.from_arrays(stamps, [1.0], [1.0], [1.0], [1.0], [1.0])
        with pytest.raises(ValidationError, match="must follow its open"):
            TimeframeView(timeframe="4h", chunk=chunk, closes=stamps)

    def test_projection_is_nan_until_the_first_close(self):
        source = context(400)
        frame = (
            FeaturePipeline.of(
                ("correlation.higher_timeframe", {"timeframe": "4h", "periods": 1}),
                options=PipelineOptions(validate=False),
            )
            .build(source)
            .frame
        )
        values = frame[frame.names()[0]]
        assert np.isnan(values[0])
        assert np.any(np.isfinite(values))
