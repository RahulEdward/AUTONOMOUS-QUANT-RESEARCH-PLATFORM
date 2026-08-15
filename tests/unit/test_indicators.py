"""Unit tests for the indicator engine.

Three properties carry most of the weight here, and they are the three that
cannot be checked by reading the code.

**An indicator's value does not depend on how it was computed.** Vectorised,
level-parallel, chunk-streamed and bar-at-a-time must all produce the same
column, so most of this suite is comparisons rather than expected values baked
into fixtures. The expected values live in
:mod:`tests.unit.test_indicator_reference`, against an independent reference.

**Nothing reads a future bar.** That one cannot be checked by comparison against
another mode, so it is checked directly: every registered indicator is computed
twice, once over a series and once over a truncated prefix of it, and the
overlapping values must agree. This is Module 011's sweep applied to a catalogue
whose whole purpose is to be consumed by a strategy, and its control case - a
deliberately forward-looking indicator, which must disagree - is asserted too.

**No arithmetic is duplicated.** The standing gate is structural, so it is
tested structurally: every indicator declares what it reuses, the catalogue is
read as source, and a module that imports NumPy's own reductions instead of
Module 011's kernels fails the build.
"""

from __future__ import annotations

import ast
import importlib
import json
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from aqrp.core.errors import (
    DataIntegrityError,
    DuplicateRegistrationError,
    NotFoundError,
    ValidationError,
)
from aqrp.domain.chunks import BarChunk, iter_slices
from aqrp.features import (
    REGISTRY,
    FeatureContext,
    FeaturePipeline,
    FeatureRegistry,
    PipelineOptions,
)
from aqrp.features.spec import FeatureKind
from aqrp.indicators import (
    INDICATOR_FAMILY,
    INDICATORS,
    BoundIndicator,
    Constraint,
    Indicator,
    IndicatorCache,
    IndicatorCacheKey,
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    IndicatorPipeline,
    IndicatorRegistry,
    IndicatorStream,
    LookAhead,
    Parameter,
    ParameterSchema,
    PriceSource,
    StreamingSemantics,
    indicator_cache_key,
    register_indicator,
    sma_seed,
    warmup as warmup_algebra,
)

pytestmark = pytest.mark.unit

#: Where the catalogue's source lives, for the structural checks.
CATALOGUE = Path(__file__).resolve().parents[2] / "src" / "aqrp" / "indicators" / "catalogue"


def bars(count: int, *, seed: int = 5, level: float = 100.0) -> BarChunk:
    """Build a synthetic hourly series with reproducible pseudo-random prices."""
    stamps = np.arange(
        np.datetime64("2026-01-05T00:00", "ns"),
        np.datetime64("2026-01-05T00:00", "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(seed)
    close = level + np.cumsum(generator.normal(0.0, level * 0.003, count))
    spread = np.abs(generator.normal(0.0, level * 0.002, count)) + level * 0.0002
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 5000, count).astype(float),
    )


def context(count: int = 600, *, seed: int = 5) -> FeatureContext:
    """Build a context over a synthetic series."""
    return FeatureContext(chunk=bars(count, seed=seed))


def flat(count: int, price: float = 100.0, volume: float = 0.0) -> FeatureContext:
    """Build a context whose price never moves and whose bars have no range."""
    stamps = np.arange(
        np.datetime64("2026-01-05T00:00", "ns"),
        np.datetime64("2026-01-05T00:00", "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    level = np.full(count, price)
    return FeatureContext(
        chunk=BarChunk.from_arrays(stamps, level, level, level, level, np.full(count, volume))
    )


def sample() -> tuple[BoundIndicator, ...]:
    """Bind every shipped indicator at its published defaults."""
    return tuple(INDICATORS.bind(name) for name in INDICATORS.list())


class TestParameters:
    def test_an_integer_parameter_accepts_an_integral_float(self):
        # JSON has no integer type, so a stored specification round-trips 14 as
        # 14.0 and refusing it would make every record unreadable.
        period = Parameter.integer("period", 14, "Averaging length.")
        assert period.validate(14.0) == 14
        with pytest.raises(ValidationError, match="whole number"):
            period.validate(14.5)

    def test_a_boolean_is_not_an_integer(self):
        # Python says True == 1, which would silently become a one-bar average.
        period = Parameter.integer("period", 14, "Averaging length.")
        with pytest.raises(ValidationError, match="not a switch"):
            period.validate(True)

    def test_a_value_below_the_minimum_is_refused_rather_than_clamped(self):
        period = Parameter.integer("period", 14, "Averaging length.", minimum=1)
        with pytest.raises(ValidationError, match="below its permitted minimum"):
            period.validate(0)

    def test_an_infinite_real_is_refused(self):
        multiplier = Parameter.real("multiplier", 2.0, "Band width.", minimum=0.0)
        with pytest.raises(ValidationError, match="must be finite"):
            multiplier.validate(float("inf"))

    def test_a_text_parameter_only_accepts_its_choices(self):
        source = Parameter.text("source", "close", "Which price.", choices=("close", "open"))
        assert source.validate("open") == "open"
        with pytest.raises(ValidationError, match="does not accept that value"):
            source.validate("midpoint")

    def test_a_declaration_whose_default_breaks_its_own_bounds_is_refused(self):
        with pytest.raises(ValidationError, match="below its permitted minimum"):
            Parameter.integer("period", 0, "Averaging length.", minimum=1)

    def test_an_undeclared_parameter_is_refused_rather_than_ignored(self):
        # A misspelled `perid=14` that silently used the default is a study that
        # reported one parameterisation and computed another.
        with pytest.raises(ValidationError, match="not declared"):
            INDICATORS.validate("rsi", {"perid": 14})

    def test_omitted_parameters_take_their_published_defaults(self):
        assert INDICATORS.validate("macd", {"fast": 8}) == {
            "fast": 8,
            "slow": 26,
            "signal": 9,
            "source": "close",
        }

    def test_an_incompatible_combination_names_its_reason(self):
        with pytest.raises(ValidationError, match="incompatible combination") as error:
            INDICATORS.validate("macd", {"fast": 30, "slow": 20})
        assert "shorter" in str(error.value)

    def test_a_constraint_naming_an_undeclared_parameter_is_refused(self):
        with pytest.raises(ValidationError, match="undeclared parameter"):
            ParameterSchema(
                parameters=(Parameter.integer("fast", 12, "Fast length."),),
                constraints=(Constraint.ordered("fast", "slow", reason="ordering matters"),),
            )

    def test_parameter_order_does_not_change_a_binding(self):
        first = INDICATORS.bind("macd", fast=8, slow=21)
        second = INDICATORS.bind("macd", slow=21, fast=8)
        assert first == second
        assert first.fingerprint() == second.fingerprint()


class TestContract:
    def test_every_indicator_declares_the_whole_contract(self):
        for definition in INDICATORS:
            described = definition.describe()
            for field in (
                "name",
                "version",
                "category",
                "summary",
                "formula",
                "reference",
                "parameters",
                "outputs",
                "look_ahead",
                "streaming",
                "vectorised",
                "deterministic",
                "reuses",
                "default_warmup",
            ):
                assert field in described, f"{definition.name} omits {field}"

    def test_a_bound_indicator_satisfies_the_protocol(self):
        assert isinstance(INDICATORS.bind("rsi"), Indicator)

    def test_every_shipped_indicator_is_causal_vectorised_and_deterministic(self):
        for definition in INDICATORS:
            assert definition.look_ahead is LookAhead.CAUSAL, definition.name
            assert definition.vectorised, definition.name
            assert definition.deterministic, definition.name

    def test_a_look_ahead_class_disagreeing_with_its_family_is_refused(self):
        # Module 011 derives `leaks` from the feature kind, so an indicator that
        # declared itself causal while registering as a label would be described
        # one way by the registry and another by the frame it lands in.
        with pytest.raises(ValidationError, match="disagrees with its computation family"):
            IndicatorDefinition(
                name="dishonest",
                version="1.0.0",
                category=IndicatorCategory.PRICE,
                kind=FeatureKind.LABEL,
                summary="Claims to be causal while registering as a label.",
                schema=ParameterSchema(),
                outputs=(
                    IndicatorOutput("dishonest", "Nothing.", warmup=warmup_algebra.immediate),
                ),
                compute=lambda ctx, bound: {"": np.zeros(len(ctx))},
                formula="0",
                reference="None.",
            )

    def test_a_malformed_version_is_refused(self):
        with pytest.raises(ValidationError, match="three dot-separated numbers"):
            _definition(version="1.0")

    def test_outputs_must_begin_with_the_primary(self):
        with pytest.raises(ValidationError, match="first output must be the primary"):
            _definition(
                outputs=(
                    IndicatorOutput(
                        "secondary", "A band.", warmup=warmup_algebra.immediate, suffix="_upper"
                    ),
                )
            )

    def test_an_indicator_that_reads_the_bars_refuses_an_input_column(self):
        with pytest.raises(ValidationError, match="cannot be applied to another column"):
            INDICATORS.get("adx").bind_values({}, inputs=("close",))

    def test_a_wrong_length_column_is_refused(self):
        definition = _definition(compute=lambda ctx, bound: {"": np.zeros(len(ctx) + 1)})
        with pytest.raises(ValidationError, match="wrong length"):
            definition.bind().compute(context(20))

    def test_an_undeclared_output_is_refused(self):
        definition = _definition(
            compute=lambda ctx, bound: {"": np.zeros(len(ctx)), "_extra": np.zeros(len(ctx))}
        )
        with pytest.raises(ValidationError, match="outputs it did not declare"):
            definition.bind().compute(context(20))

    def test_the_column_name_carries_the_family_and_the_parameters(self):
        bound = INDICATORS.bind("sma", period=50)
        assert bound.column == "indicator_sma_50"
        assert bound.column.startswith(f"{INDICATOR_FAMILY}_")

    def test_a_multi_output_indicator_names_each_column(self):
        bound = INDICATORS.bind("bollinger_bands", period=20)
        assert bound.column_for("upper") == "indicator_bollinger_bands_2_20_upper"
        assert set(bound.column_names()) == {
            bound.column_for(name) for name in bound.definition.output_names()
        }

    def test_asking_for_an_output_an_indicator_does_not_produce_is_refused(self):
        with pytest.raises(ValidationError, match="does not produce that output"):
            INDICATORS.bind("rsi").column_for("signal")


class TestRegistry:
    def test_the_shipped_catalogue_is_registered_on_import(self):
        assert len(INDICATORS) >= 38
        assert "rsi" in INDICATORS
        assert not INDICATORS.exists("nonesuch")

    def test_every_indicator_is_also_a_feature(self):
        # The bridge, asserted: an indicator that was not registered as a feature
        # would not be ordered, warmed up, cached or leak-checked by Module 011.
        for definition in INDICATORS:
            assert definition.factory in REGISTRY, definition.name
        assert set(REGISTRY.names(family=INDICATOR_FAMILY)) == {
            definition.factory for definition in INDICATORS
        }

    def test_a_duplicate_name_is_refused(self):
        registry = IndicatorRegistry(features=FeatureRegistry())
        register_indicator(_definition(), registry=registry)
        with pytest.raises(DuplicateRegistrationError):
            register_indicator(_definition(), registry=registry)

    def test_a_replacement_must_carry_a_greater_version(self):
        registry = IndicatorRegistry(features=FeatureRegistry())
        register_indicator(_definition(version="1.2.0"), registry=registry)
        with pytest.raises(ValidationError, match="strictly greater version"):
            register_indicator(_definition(version="1.2.0"), registry=registry, replace=True)
        register_indicator(_definition(version="1.10.0"), registry=registry, replace=True)
        assert registry.get("example").version == "1.10.0"

    def test_versions_compare_numerically_rather_than_lexically(self):
        # "1.10.0" sorts below "1.9.0" as text and above it as a version.
        assert _definition(version="1.10.0").release > _definition(version="1.9.0").release

    def test_unregistering_removes_the_feature_too(self):
        registry = IndicatorRegistry(features=FeatureRegistry())
        definition = register_indicator(_definition(), registry=registry)
        registry.unregister("example")
        assert not registry.exists("example")
        assert definition.factory not in registry.features

    def test_unregistering_something_absent_names_the_alternatives(self):
        with pytest.raises(NotFoundError):
            INDICATORS.unregister("nonesuch")

    def test_lookup_failure_suggests_close_matches(self):
        with pytest.raises(NotFoundError) as error:
            INDICATORS.get("stochastic_rs")
        assert "stochastic_rsi" in str(error.value)

    def test_search_looks_beyond_the_name(self):
        assert "macd" in INDICATORS.search("convergence")
        assert "adx" in INDICATORS.search("Wilder")
        assert INDICATORS.search("   ") == ()

    def test_categories_report_every_category_including_empty_ones(self):
        counts = INDICATORS.categories()
        assert set(counts) == {category.value for category in IndicatorCategory}
        assert sum(counts.values()) == len(INDICATORS)

    def test_listing_by_category_is_a_subset(self):
        momentum = INDICATORS.list(category=IndicatorCategory.MOMENTUM)
        assert set(momentum) <= set(INDICATORS.list())
        assert all(INDICATORS.get(name).category is IndicatorCategory.MOMENTUM for name in momentum)

    def test_registration_is_deterministic_whatever_the_order(self):
        first = IndicatorRegistry(features=FeatureRegistry())
        second = IndicatorRegistry(features=FeatureRegistry())
        definitions = [_definition(name=name) for name in ("beta", "alpha", "gamma")]
        for definition in definitions:
            first.register(definition)
        for definition in reversed(definitions):
            second.register(definition)
        assert first.list() == second.list()
        assert first.describe() == second.describe()

    def test_an_extension_needs_no_change_to_the_engine(self):
        registry = IndicatorRegistry(features=FeatureRegistry())
        register_indicator(_definition(name="midpoint"), registry=registry)
        result = IndicatorPipeline.of("midpoint", registry=registry).build(context(50))
        assert result.names() == ("indicator_midpoint",)


class TestSerialisation:
    def test_metadata_is_json_ready(self):
        for bound in sample():
            payload = json.loads(json.dumps(bound.metadata()))
            assert payload["name"] == bound.name
            assert payload["warmup"] == bound.warmup

    def test_a_binding_round_trips_through_its_parameters(self):
        original = INDICATORS.bind("bollinger_bands", period=30, multiplier=2.5)
        rebuilt = INDICATORS.bind("bollinger_bands", **original.as_dict())
        assert rebuilt == original
        assert rebuilt.fingerprint() == original.fingerprint()

    def test_a_binding_round_trips_through_a_feature_specification(self):
        original = INDICATORS.bind("macd", fast=8, slow=21)
        spec = original.spec()
        rebuilt = INDICATORS.get("macd").bind_values(spec.as_dict(), inputs=spec.inputs)
        assert rebuilt == original

    def test_the_fingerprint_covers_the_version(self):
        # Two versions of one convention produce different numbers under one
        # name, so a digest that ignored the version would serve one study the
        # other's values.
        bound = INDICATORS.bind("rsi")
        newer = _definition(name="rsi", version="2.0.0").bind()
        assert bound.fingerprint() != newer.fingerprint()

    def test_the_pipeline_fingerprint_changes_with_a_parameter(self):
        assert IndicatorPipeline.of(("rsi", {"period": 14})).fingerprint() != (
            IndicatorPipeline.of(("rsi", {"period": 21})).fingerprint()
        )

    def test_the_pipeline_fingerprint_ignores_execution_options(self):
        specs = ("rsi", "atr")
        serial = IndicatorPipeline.of(*specs)
        parallel = IndicatorPipeline.of(*specs, options=PipelineOptions(workers=8))
        assert serial.fingerprint() == parallel.fingerprint()


class TestWarmup:
    @pytest.mark.parametrize("bound", sample(), ids=lambda bound: bound.name)
    def test_every_declared_warm_up_is_exactly_what_the_column_shows(self, bound):
        # Not merely "at least": a declaration larger than the truth discards
        # usable data, and a declaration smaller than it feeds a model rows
        # computed from a partial window.
        source = context(600)
        values = bound.compute(source)
        for output in bound.definition.outputs:
            column = values[output.suffix]
            finite = np.flatnonzero(np.isfinite(column))
            assert finite.size, f"{bound.name}.{output.name} computed nothing"
            assert int(finite[0]) == output.warmup_for(bound), f"{bound.name}.{output.name}"

    def test_an_indicator_warm_up_is_the_longest_of_its_outputs(self):
        bound = INDICATORS.bind("macd")
        assert bound.warmup == max(output.warmup_for(bound) for output in bound.definition.outputs)
        assert bound.warmup > bound.definition.output("macd").warmup_for(bound)

    def test_warm_up_follows_the_parameters_rather_than_a_constant(self):
        assert INDICATORS.bind("sma", period=10).warmup == 9
        assert INDICATORS.bind("sma", period=200).warmup == 199

    def test_chained_stages_add_and_parallel_branches_take_the_longest(self):
        assert warmup_algebra.chain(warmup_algebra.simple(26), warmup_algebra.simple(9)) == 33
        assert (
            warmup_algebra.longest(warmup_algebra.exponential(12), warmup_algebra.exponential(26))
            == 25
        )

    def test_warm_up_composes_through_a_three_indicator_chain(self):
        # A -> B -> C: the composed warm-up must account for every link, which
        # is the accounting a maximum would get wrong.
        pipeline = FeaturePipeline.of(
            ("indicator.atr", {"period": 14}),
            ("indicator.sma", {"period": 10}, ("indicator_atr_14",)),
            ("indicator.roc", {"period": 5}, ("indicator_sma_10",)),
            options=PipelineOptions(validate=False),
        )
        plan = pipeline.plan
        assert plan.warmup["indicator_atr_14"] == 14
        assert plan.warmup["indicator_sma_10"] == 14 + 9
        assert plan.warmup["indicator_roc_5"] == 14 + 9 + 5

    def test_a_negative_warm_up_is_refused(self):
        definition = _definition(
            outputs=(IndicatorOutput("example", "Nothing.", warmup=lambda bound: -1),)
        )
        bound = definition.bind()
        with pytest.raises(ValidationError, match="must not be negative"):
            assert bound.warmup

    def test_the_seeding_convention_gives_a_finite_warm_up(self):
        seeded = sma_seed(np.arange(1.0, 11.0), 4)
        assert np.isnan(seeded[:3]).all()
        assert seeded[3] == pytest.approx(2.5)
        assert seeded[4:].tolist() == [5.0, 6.0, 7.0, 8.0, 9.0, 10.0]


class TestLookAhead:
    """The check no comparison between modes can make."""

    @pytest.mark.parametrize("bound", sample(), ids=lambda bound: bound.name)
    def test_every_indicator_agrees_with_itself_on_a_truncated_series(self, bound):
        full = context(600)
        cut = 450
        truncated = FeatureContext(chunk=full.chunk.slice(0, cut))
        whole = bound.compute(full)
        prefix = bound.compute(truncated)
        for output in bound.definition.outputs:
            assert np.allclose(
                prefix[output.suffix], whole[output.suffix][:cut], equal_nan=True, atol=1e-9
            ), f"{bound.name}.{output.name} disagrees on a truncated series - it reads a future bar"

    def test_a_forward_looking_indicator_does_disagree(self):
        # The control: the sweep above is only meaningful if it can fail.
        registry = IndicatorRegistry(features=FeatureRegistry())
        definition = register_indicator(
            IndicatorDefinition(
                name="peek",
                version="1.0.0",
                category=IndicatorCategory.PRICE,
                kind=FeatureKind.LABEL,
                summary="Tomorrow's close, which no honest indicator may read.",
                schema=ParameterSchema(),
                outputs=(
                    IndicatorOutput(
                        "peek",
                        "The next bar's close.",
                        warmup=warmup_algebra.immediate,
                        look_ahead=LookAhead.LABEL_GENERATING,
                    ),
                ),
                compute=lambda ctx, bound: {
                    "": np.append(ctx.chunk.close[1:], np.nan).astype(np.float64)
                },
                formula="C(t+1)",
                reference="Nothing; this exists only to prove the sweep can fail.",
                look_ahead=LookAhead.LABEL_GENERATING,
            ),
            registry=registry,
        )
        full = context(300)
        cut = 200
        bound = definition.bind()
        whole = bound.compute(full)[""]
        prefix = bound.compute(FeatureContext(chunk=full.chunk.slice(0, cut)))[""]
        assert not np.allclose(prefix, whole[:cut], equal_nan=True)

    def test_a_forward_looking_indicator_is_flagged_in_the_frame(self):
        registry = IndicatorRegistry(features=FeatureRegistry())
        register_indicator(
            IndicatorDefinition(
                name="peek",
                version="1.0.0",
                category=IndicatorCategory.PRICE,
                kind=FeatureKind.LABEL,
                summary="Tomorrow's close.",
                schema=ParameterSchema(),
                outputs=(
                    IndicatorOutput(
                        "peek",
                        "The next bar's close.",
                        warmup=warmup_algebra.immediate,
                        look_ahead=LookAhead.LABEL_GENERATING,
                    ),
                ),
                compute=lambda ctx, bound: {
                    "": np.append(ctx.chunk.close[1:], np.nan).astype(np.float64)
                },
                formula="C(t+1)",
                reference="Nothing.",
                look_ahead=LookAhead.LABEL_GENERATING,
            ),
            registry=registry,
        )
        frame = IndicatorPipeline.of("peek", registry=registry).build(context(100)).frame
        assert frame.leaking() == ("indicator_peek",)
        assert frame.to_matrix().shape[1] == 0

    def test_no_shipped_indicator_lands_in_a_forward_looking_family(self):
        for definition in INDICATORS:
            assert not definition.kind.is_forward_looking, definition.name


class TestNonFiniteHandling:
    def test_a_leading_gap_does_not_poison_the_column(self):
        source = context(200)
        close = source.chunk.close.copy()
        close[0] = np.nan
        broken = FeatureContext(
            chunk=BarChunk.from_arrays(
                source.chunk.timestamps,
                close,
                source.chunk.high,
                source.chunk.low,
                close,
                source.chunk.volume,
            )
        )
        values = INDICATORS.bind("sma", period=20).compute(broken)[""]
        assert np.isfinite(values[-1])

    def test_an_isolated_gap_affects_only_the_windows_that_contain_it(self):
        source = context(200)
        close = source.chunk.close.copy()
        close[100] = np.nan
        broken = FeatureContext(
            chunk=BarChunk.from_arrays(
                source.chunk.timestamps,
                close,
                source.chunk.high,
                source.chunk.low,
                close,
                source.chunk.volume,
            )
        )
        values = INDICATORS.bind("sma", period=20).compute(broken)[""]
        assert np.isnan(values[100:120]).all()
        assert np.isfinite(values[120:]).all()

    def test_a_flat_series_has_no_relative_strength(self):
        # A window in which the price never moved has no relative strength, and
        # 0, 50 and 100 are all values a study would read as information.
        values = INDICATORS.bind("rsi").compute(flat(100))[""]
        assert np.isnan(values).all()

    def test_a_flat_range_gives_no_position_within_it(self):
        values = INDICATORS.bind("stochastic").compute(flat(100))[""]
        assert np.isnan(values).all()

    def test_a_zero_range_bar_contributes_nothing_to_accumulation(self):
        values = INDICATORS.bind("accumulation_distribution").compute(flat(50, volume=100.0))[""]
        assert np.all(values == 0.0)

    def test_unreported_volume_is_not_a_zero_average(self):
        values = INDICATORS.bind("volume_sma", period=10).compute(flat(50, volume=0.0))[""]
        assert np.isnan(values).all()

    @pytest.mark.parametrize("level", [1e-8, 1e8])
    def test_extreme_price_levels_stay_finite(self, level: float):
        source = FeatureContext(chunk=bars(300, level=level))
        for bound in sample():
            for output in bound.definition.outputs:
                column = bound.compute(source)[output.suffix]
                usable = column[np.isfinite(column)]
                assert usable.size, f"{bound.name}.{output.name} at level {level}"
                assert not np.isinf(column).any(), f"{bound.name}.{output.name}"

    def test_insufficient_history_is_all_warm_up_rather_than_an_error(self):
        values = INDICATORS.bind("sma", period=50).compute(context(20))[""]
        assert np.isnan(values).all()

    def test_duplicate_timestamps_compute_without_inventing_a_value(self):
        # The quality engine's job is to refuse these; an indicator's job is to
        # treat them as the bars they are rather than to guess.
        stamps = np.repeat(
            np.arange(
                np.datetime64("2026-01-05T00:00", "ns"),
                np.datetime64("2026-01-05T00:00", "ns") + np.timedelta64(30, "h"),
                np.timedelta64(1, "h"),
            ),
            2,
        )
        close = np.linspace(100.0, 110.0, len(stamps))
        source = FeatureContext(
            chunk=BarChunk.from_arrays(
                stamps, close, close + 0.1, close - 0.1, close, np.full(len(stamps), 10.0)
            )
        )
        values = INDICATORS.bind("sma", period=10).compute(source)[""]
        assert np.isfinite(values[-1])

    def test_no_indicator_produces_an_infinity_on_a_degenerate_series(self):
        source = flat(120, volume=0.0)
        for bound in sample():
            for output in bound.definition.outputs:
                column = bound.compute(source)[output.suffix]
                assert not np.isinf(column).any(), f"{bound.name}.{output.name}"


class TestExecutionModes:
    def test_the_parallel_mode_agrees_with_the_serial_one(self):
        entries = ("rsi", "atr", "bollinger_bands", "adx", "stochastic", "cci")
        source = context(60_000)
        serial = IndicatorPipeline.of(*entries).build(source).frame
        parallel = (
            IndicatorPipeline.of(*entries, options=PipelineOptions(workers=4)).build(source).frame
        )
        assert serial.names() == parallel.names()
        for name in serial.names():
            assert np.allclose(serial[name], parallel[name], equal_nan=True), name

    def test_the_chunked_mode_is_exact_for_bounded_window_indicators(self):
        pipeline = IndicatorPipeline.of("sma", "donchian_channels", "williams_r", "cci")
        assert pipeline.inexact_indicators == ()
        source = context(1_000)
        whole = pipeline.build(source).frame
        pieces = list(pipeline.stream(iter_slices(source.chunk, 137)))
        assert sum(len(piece) for piece in pieces) == len(whole)
        for name in whole.names():
            streamed = np.concatenate([piece[name] for piece in pieces])
            start = pipeline.warmup
            assert np.allclose(streamed[start:], whole[name][start:], equal_nan=True), name

    def test_an_exponentially_smoothed_indicator_is_named_rather_than_hidden(self):
        pipeline = IndicatorPipeline.of("ema", "obv", "sma")
        assert pipeline.inexact_indicators == ("ema", "obv")

    @pytest.mark.parametrize(
        "bound",
        [b for b in sample() if b.definition.streaming is StreamingSemantics.EXACT],
        ids=lambda bound: bound.name,
    )
    def test_the_bar_at_a_time_path_equals_the_vectorised_one(self, bound):
        chunk = bars(300)
        whole = bound.compute(FeatureContext(chunk=chunk))
        stream = IndicatorStream(bound)
        assert stream.is_exact
        updates = stream.extend(chunk)
        for output in bound.definition.outputs:
            streamed = np.array([update.values[output.name] for update in updates])
            assert np.allclose(streamed, whole[output.suffix], equal_nan=True, atol=1e-12), (
                f"{bound.name}.{output.name}"
            )

    def test_a_convergent_indicator_converges_rather_than_matching(self):
        bound = INDICATORS.bind("ema", period=20)
        chunk = bars(400)
        whole = bound.compute(FeatureContext(chunk=chunk))[""]
        tight = np.array([u.values["ema"] for u in IndicatorStream(bound).extend(chunk)])
        wide = np.array(
            [u.values["ema"] for u in IndicatorStream(bound, history=150).extend(chunk)]
        )
        assert not np.allclose(tight[-50:], whole[-50:], atol=1e-9)
        assert np.max(np.abs(wide[-50:] - whole[-50:])) < np.max(np.abs(tight[-50:] - whole[-50:]))

    def test_a_stream_refuses_a_buffer_it_can_never_fill(self):
        with pytest.raises(ValidationError, match="warm-up plus one"):
            IndicatorStream(INDICATORS.bind("sma", period=20), history=5)

    def test_a_reset_stream_starts_again(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=3))
        stream.extend(bars(10))
        assert stream.seen == 10
        stream.reset()
        assert stream.seen == 0
        assert stream.describe()["buffered"] == 0

    def test_an_out_of_order_bar_is_refused_by_the_stream(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=3))
        stream.extend(bars(5))
        with pytest.raises(DataIntegrityError):
            stream.update(
                timestamp=np.datetime64("2020-01-01T00:00", "ns"),
                open=1.0,
                high=1.0,
                low=1.0,
                close=1.0,
                volume=1.0,
            )


class TestCache:
    def test_a_repeated_computation_is_served(self):
        cache = IndicatorCache(max_bytes=8 * 1024 * 1024)
        bound = INDICATORS.bind("atr")
        source = context(400)
        first = cache.compute(bound, source, symbol="EURUSD", timeframe="1h")
        second = cache.compute(bound, source, symbol="EURUSD", timeframe="1h")
        assert cache.statistics().hits >= 1
        assert np.allclose(first[""], second[""], equal_nan=True)

    def test_the_key_separates_two_instruments_of_the_same_shape(self):
        # Two pairs loaded over the same span with the same bar count share a
        # derived context digest; without the symbol this is undetectable.
        source = context(400)
        bound = INDICATORS.bind("atr")
        assert indicator_cache_key(bound, source, symbol="EURUSD").digest() != (
            indicator_cache_key(bound, source, symbol="GBPUSD").digest()
        )

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("version", "9.9.9"),
            ("timeframe", "1d"),
            ("dataset", "other"),
            ("execution", "float32"),
        ],
    )
    def test_every_part_of_the_key_separates_entries(self, field: str, value: str):
        base = indicator_cache_key(INDICATORS.bind("atr"), context(50), symbol="EURUSD")
        other = IndicatorCacheKey(**{**base.describe(), field: value})
        assert base.digest() != other.digest()

    def test_a_different_parameterisation_is_a_different_entry(self):
        source = context(200)
        cache = IndicatorCache(max_bytes=4 * 1024 * 1024)
        fast = cache.compute(INDICATORS.bind("sma", period=5), source)
        slow = cache.compute(INDICATORS.bind("sma", period=50), source)
        assert not np.allclose(fast[""][60:], slow[""][60:])

    def test_a_partial_hit_is_treated_as_a_miss(self):
        # Returning some columns and recomputing the rest would leave a band
        # whose upper line came from one build and whose middle came from another.
        cache = IndicatorCache(max_bytes=4 * 1024 * 1024)
        bound = INDICATORS.bind("bollinger_bands")
        source = context(200)
        key = indicator_cache_key(bound, source)
        cache.put(key, {"": bound.compute(source)[""]})
        assert cache.get(key, bound.definition.suffixes()) is None

    def test_the_cache_is_bounded_in_bytes(self):
        cache = IndicatorCache(max_bytes=4096)
        source = context(100)
        for period in range(5, 40):
            cache.compute(INDICATORS.bind("sma", period=period), source)
        assert cache.nbytes <= 4096
        assert cache.statistics().evictions > 0

    def test_clearing_keeps_the_counters(self):
        cache = IndicatorCache(max_bytes=1024 * 1024)
        cache.compute(INDICATORS.bind("sma"), context(100))
        cache.clear()
        assert len(cache) == 0
        assert cache.statistics().misses >= 1


class TestComposition:
    def test_an_indicator_of_an_indicator(self):
        result = (
            FeaturePipeline.of(
                ("indicator.atr", {"period": 14}),
                ("indicator.ema", {"period": 10}, ("indicator_atr_14",)),
                options=PipelineOptions(validate=False),
            )
            .build(context(400))
            .frame
        )
        assert result.names() == ("indicator_atr_14", "indicator_ema_10")
        assert np.isfinite(result["indicator_ema_10"][-1])

    def test_an_indicator_of_a_feature(self):
        result = (
            FeaturePipeline.of(
                ("volatility.realised", {"window": 20}),
                ("indicator.rsi", {"period": 14}, ("volatility_realised_20",)),
                options=PipelineOptions(validate=False),
            )
            .build(context(400))
            .frame
        )
        assert np.isfinite(result["indicator_rsi_14"][-1])

    def test_a_feature_of_an_indicator(self):
        result = (
            FeaturePipeline.of(
                ("indicator.rsi", {"period": 14}),
                ("transform.zscore", {"window": 60}, ("indicator_rsi_14",)),
                options=PipelineOptions(validate=False),
            )
            .build(context(400))
            .frame
        )
        assert result.metadata["transform_zscore_60"].warmup == 14 + 59

    def test_an_indicator_feature_indicator_chain(self):
        result = (
            FeaturePipeline.of(
                ("indicator.atr", {"period": 14}),
                ("transform.zscore", {"window": 30}, ("indicator_atr_14",)),
                ("indicator.sma", {"period": 5}, ("transform_zscore_30",)),
                options=PipelineOptions(validate=False),
            )
            .build(context(400))
            .frame
        )
        assert result.metadata["indicator_sma_5"].warmup == 14 + 29 + 4

    def test_the_source_parameter_changes_which_series_is_read(self):
        source = context(300)
        on_close = INDICATORS.bind("sma", period=10, source="close").compute(source)[""]
        on_high = INDICATORS.bind("sma", period=10, source=PriceSource.HIGH.value).compute(source)[
            ""
        ]
        assert not np.allclose(on_close[20:], on_high[20:])

    def test_an_input_column_overrides_the_source_parameter(self):
        result = (
            FeaturePipeline.of(
                ("price.typical", {}),
                ("indicator.sma", {"period": 10, "source": "close"}, ("price_typical",)),
                options=PipelineOptions(validate=False),
            )
            .build(context(200))
            .frame
        )
        direct = INDICATORS.bind("sma", period=10, source="typical").compute(context(200))[""]
        assert np.allclose(result["indicator_sma_10"], direct, equal_nan=True)

    def test_two_bindings_of_one_indicator_need_naming(self):
        pipeline = IndicatorPipeline.of(("rsi", {"period": 7}), ("rsi", {"period": 21}))
        result = pipeline.build(context(300))
        with pytest.raises(ValidationError, match="more than one binding"):
            result.values("rsi")
        assert np.isfinite(result.frame["indicator_rsi_21"][-1])


class TestPipeline:
    def test_values_are_readable_by_indicator_and_output(self):
        result = IndicatorPipeline.of("macd").build(context(300))
        assert result.values("macd", "histogram").shape[0] == 300
        assert np.allclose(
            result.values("macd", "histogram"),
            result.values("macd") - result.values("macd", "signal"),
            equal_nan=True,
        )

    def test_asking_for_an_absent_indicator_names_the_alternatives(self):
        result = IndicatorPipeline.of("rsi").build(context(100))
        with pytest.raises(ValidationError, match="does not hold that indicator"):
            result.values("macd")

    def test_a_bad_shorthand_entry_is_refused(self):
        with pytest.raises(ValidationError, match="an indicator entry"):
            IndicatorPipeline.of(42)

    def test_the_underlying_feature_pipeline_is_reachable(self):
        pipeline = IndicatorPipeline.of("rsi", "atr")
        features = pipeline.features()
        assert isinstance(features, FeaturePipeline)
        assert features.warmup == pipeline.warmup

    def test_options_can_trim_the_warm_up(self):
        pipeline = IndicatorPipeline.of(
            ("sma", {"period": 20}), options=PipelineOptions(trim_warmup=True)
        )
        result = pipeline.build(context(200))
        assert len(result.frame) == 200 - 19
        assert np.all(np.isfinite(result.frame["indicator_sma_20"]))

    def test_the_report_measures_throughput(self):
        result = IndicatorPipeline.of("rsi").build(context(5_000))
        assert result.report.rows == 5_000
        assert result.report.values_per_second > 0

    def test_a_built_set_validates_clean(self):
        result = IndicatorPipeline.of("rsi", "atr", "sma", "macd").build(context(600))
        assert result.is_usable

    def test_describe_carries_everything_a_manifest_needs(self):
        described = IndicatorPipeline.of("rsi", "macd").describe()
        assert described["indicators"] == 2
        assert described["warmup"] > 0
        assert len(described["metadata"]) == 2
        assert "fingerprint" in described


class TestArchitecture:
    """The standing gates, enforced as tests rather than trusted."""

    def test_the_catalogue_implements_no_rolling_arithmetic_of_its_own(self):
        # The whole premise of ADR-0014. A catalogue module that summed a window
        # itself would be a second implementation of a Module 011 kernel, and the
        # two would agree until one of them was fixed.
        forbidden = {
            "cumsum",
            "convolve",
            "mean",
            "std",
            "var",
            "median",
            "sum",
            "average",
            "nanmean",
            "nanstd",
            "argmax",
            "argmin",
        }
        offenders = [
            f"{path.name}:{node.lineno} np.{node.func.attr}"
            for path in sorted(CATALOGUE.glob("*.py"))
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "np"
            and node.func.attr in forbidden
        ]
        assert offenders == [], "; ".join(offenders)

    def test_every_indicator_declares_what_it_reuses(self):
        # A few conventions really are pure arithmetic over the four prices and
        # bind to nothing; everything with a window must name its kernel.
        for definition in INDICATORS:
            windowed = any(
                parameter.name in {"period", "fast", "slow", "atr_period", "rsi_period"}
                for parameter in definition.schema
            )
            if windowed:
                assert definition.reuses, f"{definition.name} declares no reuse"

    def test_every_declared_reuse_names_something_that_exists(self):
        # A reuse entry is either a registered Module 011 feature factory or a
        # dotted path to one of its callables. Both are resolved rather than
        # trusted: a claim of reuse that names nothing is worse than no claim,
        # because it reads as evidence.
        for definition in INDICATORS:
            for target in definition.reuses:
                if target in REGISTRY:
                    continue
                assert target.startswith(("aqrp.features.", "aqrp.sessions.")), (
                    f"{definition.name}: {target}"
                )
                package, _, path = target.partition(".")
                head, _, rest = path.partition(".")
                owner: object = importlib.import_module(f"{package}.{head}")
                for part in rest.split("."):
                    if isinstance(owner, ModuleType) and not hasattr(owner, part):
                        owner = importlib.import_module(f"{owner.__name__}.{part}")
                        continue
                    assert hasattr(owner, part), f"{definition.name}: {target}"
                    owner = getattr(owner, part)

    def test_the_indicator_family_is_reserved(self):
        # A collision between an indicator and a feature would make one of them
        # unreachable, and the family prefix is what makes that impossible.
        for name in REGISTRY.names():
            if name.startswith(f"{INDICATOR_FAMILY}."):
                assert INDICATORS.exists(name.split(".", 1)[1]), name

    def test_the_feature_engine_does_not_import_the_indicator_engine(self):
        # ADR-0014's dependency edge, read from the imports rather than from the
        # prose: the docstrings mention this package by name, and a text search
        # would pass on the wrong evidence.
        source_root = Path(__file__).resolve().parents[2] / "src" / "aqrp" / "features"
        for path in sorted(source_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    assert not name.startswith("aqrp.indicators"), f"{path.name}: {name}"


def _definition(**overrides: object) -> IndicatorDefinition:
    """Build a minimal indicator definition, for the registry and contract tests."""
    fields: dict[str, object] = {
        "name": "example",
        "version": "1.0.0",
        "category": IndicatorCategory.PRICE,
        "kind": FeatureKind.PRICE,
        "summary": "Average of the bar's high and low.",
        "schema": ParameterSchema(),
        "outputs": (IndicatorOutput("example", "The midpoint.", warmup=warmup_algebra.immediate),),
        "compute": lambda ctx, bound: {"": (ctx.chunk.high + ctx.chunk.low) / 2.0},
        "formula": "(high + low) / 2",
        "reference": "Ordinary arithmetic.",
    }
    fields.update(overrides)
    return IndicatorDefinition(**fields)  # type: ignore[arg-type]
