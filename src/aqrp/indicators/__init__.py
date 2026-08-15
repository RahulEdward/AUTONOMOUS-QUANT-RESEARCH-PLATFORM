"""Module 012 - Indicator engine.

Turns the published technical conventions into something a study can request by
name, record, re-run and be held to::

    from aqrp.features import FeatureContext
    from aqrp.indicators import INDICATORS, IndicatorPipeline, IndicatorStream

    INDICATORS.list()  # every indicator, sorted
    INDICATORS.metadata("macd")  # what it is, what it takes, what it produces

    pipeline = IndicatorPipeline.of("rsi", ("macd", {"fast": 8, "slow": 21}))
    result = pipeline.build(FeatureContext(chunk=bars))

    result.values("rsi")  # by name
    result.values("macd", "histogram")  # by name and output
    result.frame.trimmed()  # without the warm-up nobody should model on
    pipeline.fingerprint()  # and the identity of this indicator set

Six properties hold everywhere in the package.

**What this package owns is convention, not computation.** Every rolling mean,
every exponential average, every extreme and every division is
:mod:`aqrp.features.kernels`, called and never copied. What is added is the part
that is genuinely an indicator's: that RSI is fourteen periods on a Wilder
average seeded from a simple mean, that MACD is 12/26/9, that a Bollinger band
is two *population* standard deviations of a twenty-period simple mean, and that
a Donchian channel includes the bar it is drawn on. The dependency runs one way
and is recorded in
`ADR-0014 <../../../docs/adr/0014-features-before-indicators.md>`_;
:mod:`aqrp.features` may not import this package.

**An indicator is a feature with a bound parameterisation.** Each one registers
its computation in Module 011's registry under the reserved ``indicator``
family, so an indicator is ordered by the same dependency graph, warmed up by
the same composition, cached by the same key, validated by the same checks and
composed with features by the same pipeline - and none of those five exists
twice. That is
`ADR-0015 <../../../docs/adr/0015-indicators-are-bound-features.md>`_, and it is
what makes ``z-score of an RSI`` and ``EMA of an ATR`` ordinary entries in a
pipeline rather than special cases.

**Warm-up is derived, never written down.** Each output states its warm-up as a
function of the parameters, built from two operations - stages in a chain add,
branches side by side take the longest - and the indicator's own warm-up is the
longest of its outputs'. Module 011's graph then composes that with everything
downstream, so a sixty-bar z-score of a MACD histogram is not meaningful for 92
bars and the frame knows it.

**Every indicator is causal, and the claim is tested rather than trusted.** The
declaration is checked against the computation family it registers under, and
then the suite recomputes every indicator over a truncated prefix of a series
and requires the overlap to agree - the sweep Module 011 established, applied to
a catalogue whose whole purpose is to be consumed by a strategy.

**The incremental path is a bounded replay, and it is exact where it can be.**
:class:`~aqrp.indicators.streaming.IndicatorStream` keeps the last ``warmup + 1``
bars and recomputes over them, so there is one implementation rather than
thirty-eight update rules that can drift from it, and a bounded-window
indicator's streamed value *equals* its whole-series value. That is
`ADR-0016 <../../../docs/adr/0016-the-incremental-path-is-a-bounded-replay.md>`_.

**What is not exact says which kind of inexact it is.**
:class:`~aqrp.indicators.contract.StreamingSemantics` distinguishes an
exponential recursion, whose buffered value converges geometrically, from a
running total, whose level is anchored to wherever the buffer began. One word
covering both would be a guarantee that holds for neither.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain, and -
    within its own layer - on :mod:`aqrp.features` (Module 011) for every
    computation and on :mod:`aqrp.sessions` (Module 008) for the local calendar
    date a session-anchored volume-weighted average price resets on. It consumes
    :class:`~aqrp.domain.chunks.BarChunk` values through a
    :class:`~aqrp.features.context.FeatureContext` and knows nothing about where
    they came from: no I/O, no configuration and no clock, so every indicator is
    testable against a hand-written twelve-bar fixture.

Submodules:
    cache: Computed columns, keyed by the convention that produced them.
    catalogue: The shipped conventions.
    components: Intermediate series more than one convention is defined on.
    contract: What every indicator must be able to say about itself.
    parameters: Typed, bounded parameters and the rules relating them.
    pipeline: The one call, and the one record.
    registry: Lookup, search, versioned replacement and the extension point.
    smoothing: How a recursive average is started.
    sources: Which series an indicator is computed on.
    streaming: The bar-at-a-time path.
    warmup: Warm-up, derived rather than declared.
"""

from __future__ import annotations

# Imported for its side effect as well as its name: every definition in it calls
# `register_indicator`, so importing `aqrp.indicators` is what makes the shipped
# catalogue available. Importing it lazily instead would make
# `INDICATORS.list()` depend on whether anything had built a pipeline yet.
from aqrp.indicators import catalogue
from aqrp.indicators.cache import (
    IndicatorCache,
    IndicatorCacheKey,
    indicator_cache_key,
)
from aqrp.indicators.components import (
    directional_movement,
    stochastic_position,
    true_range,
)
from aqrp.indicators.contract import (
    INDICATOR_FAMILY,
    BoundIndicator,
    Indicator,
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    IndicatorValues,
    LookAhead,
    StreamingSemantics,
)
from aqrp.indicators.parameters import (
    Constraint,
    Parameter,
    ParameterSchema,
    ParameterType,
    Relation,
)
from aqrp.indicators.pipeline import IndicatorPipeline, IndicatorResult
from aqrp.indicators.registry import (
    INDICATORS,
    IndicatorRegistry,
    register_indicator,
)
from aqrp.indicators.smoothing import (
    exponential_mean,
    linear_weights,
    sma_seed,
    wilder_smoothed,
)
from aqrp.indicators.sources import PriceSource, price_series, series_for
from aqrp.indicators.streaming import IndicatorStream, StreamUpdate

__all__ = [
    "INDICATORS",
    "INDICATOR_FAMILY",
    "BoundIndicator",
    "Constraint",
    "Indicator",
    "IndicatorCache",
    "IndicatorCacheKey",
    "IndicatorCategory",
    "IndicatorDefinition",
    "IndicatorOutput",
    "IndicatorPipeline",
    "IndicatorRegistry",
    "IndicatorResult",
    "IndicatorStream",
    "IndicatorValues",
    "LookAhead",
    "Parameter",
    "ParameterSchema",
    "ParameterType",
    "PriceSource",
    "Relation",
    "StreamUpdate",
    "StreamingSemantics",
    "catalogue",
    "directional_movement",
    "exponential_mean",
    "indicator_cache_key",
    "linear_weights",
    "price_series",
    "register_indicator",
    "series_for",
    "sma_seed",
    "stochastic_position",
    "true_range",
    "wilder_smoothed",
]
