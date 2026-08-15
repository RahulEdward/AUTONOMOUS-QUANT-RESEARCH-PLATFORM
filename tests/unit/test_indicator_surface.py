"""The indicator engine's published surface: every accessor, every refusal.

:mod:`tests.unit.test_indicators` proves the behaviour that makes the module
*correct* - the warm-ups, the look-ahead sweep, the execution modes, the cache
key. This module proves the surface around it: that every documented accessor
answers, that every documented refusal fires, and that everything a tool renders
- a schema in a table, a binding in a log line, a stream's own description -
renders.

Kept apart rather than appended because the two suites fail for different
reasons. A failure here is a broken interface; a failure there is a wrong
number, and mixing them makes a red build harder to read.
"""

from __future__ import annotations

import numpy as np
import pytest

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import BarChunk
from aqrp.features import FeatureContext, FeatureRegistry, PipelineOptions
from aqrp.features.spec import FeatureKind
from aqrp.indicators import (
    INDICATORS,
    Constraint,
    IndicatorCache,
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    IndicatorPipeline,
    IndicatorRegistry,
    IndicatorStream,
    Parameter,
    ParameterSchema,
    ParameterType,
    PriceSource,
    Relation,
    exponential_mean,
    indicator_cache_key,
    linear_weights,
    price_series,
    series_for,
    sma_seed,
    warmup as warmup_algebra,
    wilder_smoothed,
)

pytestmark = pytest.mark.unit


def bars(count: int, *, seed: int = 5) -> BarChunk:
    """Build a synthetic hourly series with reproducible pseudo-random prices."""
    stamps = np.arange(
        np.datetime64("2026-01-05T00:00", "ns"),
        np.datetime64("2026-01-05T00:00", "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(generator.normal(0.0, 0.3, count))
    spread = np.abs(generator.normal(0.0, 0.2, count)) + 0.02
    return BarChunk.from_arrays(
        stamps,
        close,
        close + spread,
        close - spread,
        close,
        generator.integers(1, 5000, count).astype(float),
    )


def context(count: int = 200) -> FeatureContext:
    """Build a context over a synthetic series."""
    return FeatureContext(chunk=bars(count))


def definition(**overrides: object) -> IndicatorDefinition:
    """Build a minimal indicator definition."""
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


class TestParameterSurface:
    def test_a_parameter_renders_itself_for_a_human(self):
        assert "period=14" in str(Parameter.integer("period", 14, "Averaging length."))
        assert "close|open" in str(
            Parameter.text("source", "close", "Which price.", choices=("close", "open"))
        )
        assert "flag" in str(Parameter.flag("wilder", True, "Use the 1/n decay."))

    def test_a_declaration_refuses_to_be_nonsense(self):
        with pytest.raises(ValidationError, match="needs a name"):
            Parameter.integer("  ", 1, "Something.")
        with pytest.raises(ValidationError, match="one-sentence description"):
            Parameter.integer("period", 1, "   ")
        with pytest.raises(ValidationError, match="must state its permitted values"):
            Parameter(
                name="source",
                kind=ParameterType.TEXT,
                default="close",
                description="Which price.",
            )
        with pytest.raises(ValidationError, match="must not exceed its maximum"):
            Parameter.integer("period", 5, "Length.", minimum=20, maximum=10)

    def test_a_flag_refuses_a_number(self):
        with pytest.raises(ValidationError, match="is a switch"):
            Parameter.flag("wilder", True, "Use the 1/n decay.").validate(1)

    def test_a_real_parameter_refuses_a_string(self):
        with pytest.raises(ValidationError, match="is a number"):
            Parameter.real("multiplier", 2.0, "Band width.").validate("2")

    def test_a_value_above_the_maximum_is_refused(self):
        with pytest.raises(ValidationError, match="above its permitted maximum"):
            Parameter.integer("period", 5, "Length.", maximum=10).validate(50)

    def test_a_text_parameter_refuses_a_number(self):
        with pytest.raises(ValidationError, match="stated set of names"):
            Parameter.text("source", "close", "Which price.", choices=("close",)).validate(1)

    def test_a_schema_refuses_a_repeated_parameter(self):
        with pytest.raises(ValidationError, match="same parameter twice"):
            ParameterSchema(
                parameters=(
                    Parameter.integer("period", 5, "Length."),
                    Parameter.integer("period", 9, "Length again."),
                )
            )

    def test_a_schema_is_a_readable_collection(self):
        schema = INDICATORS.get("macd").schema
        assert len(schema) == 4
        assert "fast" in schema
        assert schema.names()[0] == "fast"
        assert schema.get("fast").default == 12
        assert [parameter.name for parameter in schema] == list(schema.names())
        assert any("fast < slow" in line for line in schema.lines())

    def test_asking_a_schema_for_something_it_lacks_names_what_it_has(self):
        with pytest.raises(ValidationError, match="does not accept that parameter"):
            INDICATORS.get("rsi").schema.get("multiplier")

    def test_the_other_relations_are_enforced(self):
        values = {"left": 2, "right": 2}
        Constraint(
            left="left", right="right", relation=Relation.LESS_OR_EQUAL, reason="may be equal"
        ).check(values)
        with pytest.raises(ValidationError, match="incompatible combination"):
            Constraint(
                left="left", right="right", relation=Relation.DIFFERENT, reason="must differ"
            ).check(values)

    def test_a_constraint_declaration_refuses_to_be_nonsense(self):
        with pytest.raises(ValidationError, match="names two parameters"):
            Constraint.ordered("", "slow", reason="ordering matters")
        with pytest.raises(ValidationError, match="two different parameters"):
            Constraint.ordered("fast", "fast", reason="ordering matters")
        with pytest.raises(ValidationError, match="must say why"):
            Constraint.ordered("fast", "slow", reason="  ")

    def test_a_constraint_checked_against_an_absent_parameter_is_refused(self):
        with pytest.raises(ValidationError, match="does not declare"):
            Constraint.ordered("fast", "slow", reason="ordering matters").check({"fast": 1})

    def test_a_constraint_renders_itself(self):
        rendered = str(Constraint.ordered("fast", "slow", reason="the fast one must be shorter"))
        assert "fast < slow" in rendered
        assert "shorter" in rendered


class TestSmoothingSurface:
    def test_the_seeding_helpers_refuse_a_non_positive_period(self):
        values = np.arange(10.0)
        for call in (
            lambda: sma_seed(values, 0),
            lambda: exponential_mean(values, 0),
            lambda: wilder_smoothed(values, 0),
            lambda: linear_weights(0),
        ):
            with pytest.raises(ValidationError, match="positive"):
                call()

    def test_a_seed_that_never_forms_is_all_warm_up(self):
        assert np.isnan(sma_seed(np.arange(3.0), 10)).all()

    def test_the_warm_up_algebra_refuses_impossible_values(self):
        with pytest.raises(ValidationError, match="must be positive"):
            warmup_algebra.simple(0)
        with pytest.raises(ValidationError, match="must not be negative"):
            warmup_algebra.chain(-1)
        with pytest.raises(ValidationError, match="must not be negative"):
            warmup_algebra.longest(-1)
        assert warmup_algebra.chain() == 0
        assert warmup_algebra.longest() == 0
        assert warmup_algebra.immediate(None) == 0


class TestSourceSurface:
    @pytest.mark.parametrize("source", list(PriceSource))
    def test_every_price_source_is_computable(self, source: PriceSource):
        values = price_series(context(50), source)
        assert values.shape == (50,)
        assert np.isfinite(values).all()

    def test_an_indicator_naming_neither_a_source_nor_an_input_is_refused(self):
        with pytest.raises(ValidationError, match="neither an input column nor a price source"):
            series_for(context(10), INDICATORS.bind("obv"))


class TestRegistrySurface:
    def test_the_registry_renders_itself(self):
        assert "indicator(s)" in INDICATORS.lines()[0]
        assert any("rsi" in line for line in INDICATORS.lines())
        assert "IndicatorRegistry" in repr(INDICATORS)
        assert len(list(iter(INDICATORS))) == len(INDICATORS)
        assert INDICATORS.describe()["count"] == len(INDICATORS)

    def test_binding_several_indicators_at_once(self):
        bound = INDICATORS.bind_all(("sma", "ema", "wma"), period=30)
        assert [entry.name for entry in bound] == ["sma", "ema", "wma"]
        assert all(entry.integer("period") == 30 for entry in bound)

    def test_binding_several_refuses_a_parameter_one_of_them_lacks(self):
        with pytest.raises(ValidationError, match="not declared"):
            INDICATORS.bind_all(("sma", "obv"), period=30)

    def test_a_frozen_feature_registry_refuses_a_withdrawal(self):
        # Removing the indicator while leaving its computation behind would
        # leave a factory nothing can describe, so neither half is removed.
        features = FeatureRegistry()
        registry = IndicatorRegistry(features=features)
        registry.register(definition())
        features.freeze()
        with pytest.raises(ValidationError, match="frozen"):
            registry.unregister("example")
        assert registry.exists("example")

    def test_a_frozen_feature_registry_refuses_a_registration(self):
        features = FeatureRegistry()
        features.freeze()
        with pytest.raises(ValidationError, match="frozen"):
            IndicatorRegistry(features=features).register(definition())

    def test_the_feature_registry_is_reachable(self):
        features = FeatureRegistry()
        assert IndicatorRegistry(features=features).features is features


class TestContractSurface:
    def test_a_definition_and_a_binding_render_themselves(self):
        published = INDICATORS.get("macd")
        assert published.version in str(published)
        assert "fast=12" in str(published)
        assert published.release == (1, 0, 0)
        bound = published.bind()
        assert bound.column in str(bound)
        assert bound.category is IndicatorCategory.TREND
        assert bound.real("fast") == 12.0
        assert bound.text("source") == "close"
        assert bound.value("nonesuch", default=7) == 7

    def test_an_output_describes_itself_with_and_without_a_binding(self):
        published = INDICATORS.get("macd")
        output = published.output("signal")
        assert "warmup" not in output.describe()
        assert output.describe(published.bind())["warmup"] > 0
        assert not output.is_primary
        assert published.outputs[0].is_primary

    def test_an_output_declaration_refuses_to_be_nonsense(self):
        with pytest.raises(ValidationError, match="lower case"):
            IndicatorOutput("Signal", "A line.", warmup=warmup_algebra.immediate)
        with pytest.raises(ValidationError, match="one-sentence description"):
            IndicatorOutput("signal", "  ", warmup=warmup_algebra.immediate)
        with pytest.raises(ValidationError, match="underscore followed by a name"):
            IndicatorOutput("signal", "A line.", warmup=warmup_algebra.immediate, suffix="signal")

    def test_a_definition_refuses_an_empty_or_duplicated_output_set(self):
        with pytest.raises(ValidationError, match="at least one output"):
            definition(outputs=())
        with pytest.raises(ValidationError, match="same output twice"):
            definition(
                outputs=(
                    IndicatorOutput("example", "One.", warmup=warmup_algebra.immediate),
                    IndicatorOutput(
                        "example", "Again.", warmup=warmup_algebra.immediate, suffix="_again"
                    ),
                )
            )

    def test_a_definition_must_state_its_formula_and_reference(self):
        for field in ("summary", "formula", "reference"):
            with pytest.raises(ValidationError, match="summary, its formula and its reference"):
                definition(**{field: "   "})

    def test_a_bad_indicator_name_is_refused(self):
        with pytest.raises(ValidationError, match="lower case"):
            definition(name="RSI")

    def test_more_than_one_input_column_is_refused(self):
        with pytest.raises(ValidationError, match="at most one input column"):
            INDICATORS.get("sma").bind_values({}, inputs=("close", "open"))

    def test_a_binding_reports_its_parameters_as_a_copy(self):
        bound = INDICATORS.bind("sma", period=30)
        parameters = bound.as_dict()
        parameters["period"] = 99
        assert bound.integer("period") == 30


class TestStreamSurface:
    def test_a_stream_describes_and_renders_itself(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=5))
        stream.extend(bars(20))
        described = stream.describe()
        assert described["indicator"] == "sma"
        assert described["exact"] is True
        assert described["buffered"] == 5
        assert described["seen"] == 20
        assert "history=5" in repr(stream)
        assert stream.indicator.name == "sma"

    def test_a_stream_replays_its_buffer(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=5))
        assert list(stream) == []
        stream.extend(bars(20))
        replayed = list(stream)
        assert len(replayed) == 5
        assert replayed[-1].index == 19
        assert replayed[-1].is_warm

    def test_an_update_serialises(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=3))
        update = stream.extend(bars(5))[-1]
        described = update.describe()
        assert described["warm"] is True
        assert described["timestamp"].startswith("2026-01-05")
        assert set(described["values"]) == {"sma"}

    def test_an_empty_chunk_produces_no_updates(self):
        stream = IndicatorStream(INDICATORS.bind("sma", period=3))
        assert stream.extend(bars(5).slice(0, 0)) == ()


class TestCacheSurface:
    def test_the_cache_renders_itself(self):
        cache = IndicatorCache(max_bytes=1024 * 1024)
        cache.compute(INDICATORS.bind("sma"), context(100))
        assert "IndicatorCache" in repr(cache)
        assert cache.nbytes > 0
        assert len(cache) == 1

    def test_a_key_describes_itself(self):
        key = indicator_cache_key(INDICATORS.bind("sma"), context(20), symbol="EURUSD")
        described = key.describe()
        assert described["symbol"] == "EURUSD"
        assert described["parameters"]["period"] == 20
        assert key.for_output("").endswith("/primary")
        assert key.for_output("_upper").endswith("/_upper")

    def test_a_zero_byte_ceiling_is_refused(self):
        with pytest.raises(ValidationError, match="positive byte ceiling"):
            IndicatorCache(max_bytes=0)


class TestPipelineSurface:
    def test_a_pipeline_renders_and_extends(self):
        pipeline = IndicatorPipeline.of("rsi")
        assert "indicator(s)" in pipeline.lines()[0]
        assert len(pipeline.extended("atr")) == 2
        assert len(list(iter(pipeline))) == 1
        options = PipelineOptions(workers=2)
        assert pipeline.with_options(options).options is options

    def test_a_result_renders_and_reports_its_bindings(self):
        result = IndicatorPipeline.of("rsi", "atr").build(context(200))
        assert any("rsi" in line for line in result.lines())
        assert {entry["name"] for entry in result.metadata()} == {"rsi", "atr"}
        assert result.binding("rsi").name == "rsi"

    def test_a_binding_may_be_passed_directly(self):
        bound = INDICATORS.bind("rsi", period=21)
        assert IndicatorPipeline.of(bound).columns() == ("indicator_rsi_21",)

    def test_an_input_column_may_be_named_in_the_shorthand(self):
        pipeline = IndicatorPipeline.of(
            ("atr", {"period": 14}),
            ("sma", {"period": 5}, ("indicator_atr_14",)),
        )
        assert pipeline.build(context(200)).is_usable
