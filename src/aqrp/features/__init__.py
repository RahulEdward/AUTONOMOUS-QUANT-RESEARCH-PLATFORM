"""Module 011 - Feature engineering engine.

Turns bars into model inputs, and turns the *recipe* into something a study can
record, re-run and be held to::

    from aqrp.features import FeatureContext, FeaturePipeline

    pipeline = FeaturePipeline.of(
        "returns.log",
        ("volatility.atr", {"window": 14}),
        ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
        ("labels.forward_return", {"horizon": 5}),
    )
    result = pipeline.build(FeatureContext(chunk=bars))

    result.frame.trimmed()  # the columns, without their warm-up
    result.frame.to_matrix()  # inputs only - the label is excluded by default
    result.validation.lines()  # what is wrong with them
    pipeline.fingerprint()  # and the identity of this feature set

Five properties hold everywhere in the package.

**A feature is a fingerprinted specification, not a column of numbers.** A
column cannot be checked, rebuilt, or compared with another study's column of
the same name. :class:`~aqrp.features.spec.FeatureSpec` digests the factory, the
parameters and the inputs, and that digest is what the cache keys on and what a
run manifest stores.

**Nothing reads a future bar except the label family, and the label family says
so.** :attr:`~aqrp.features.spec.FeatureKind.LABEL` is the only forward-looking
kind, ``leaks`` is derived from the kind rather than from a flag an author can
forget, labels are excluded from
:meth:`~aqrp.features.frame.FeatureFrame.to_matrix` by default, and
:mod:`aqrp.features.catalogue.transform` refuses a negative lag - so there is no
unflagged way to shift a column forward.

**Warm-up is accounted for along the whole dependency chain.** A 20-bar z-score
of a 14-bar average is not meaningful for 33 bars, not 20.
:mod:`aqrp.features.graph` composes it, the pipeline records the larger of the
declared and the measured value, and
:meth:`~aqrp.features.frame.FeatureFrame.trimmed` removes exactly that many rows.

**Scalers are rolling by default.** A z-score fitted on the whole sample tells a
bar in 2019 what the market did in 2024; the backtest improves and the
improvement is fictional. Every transform here uses a trailing window, and the
selectors are fitted on a training frame and *applied* to another - a two-step
shape that makes the mistake visible.

**The three execution modes agree.** Vectorised, level-parallel and streaming
produce identical columns; the streaming mode carries the plan's warm-up as an
overlap between chunks, so it is exact rather than approximate.

What this package does *not* own is convention. A rolling standard deviation
here takes its window as a parameter and claims nothing; a Bollinger band is an
*indicator*, and Module 012 binds these kernels to their published
parameterisations rather than reimplementing them - see
`ADR-0014 <../../../docs/adr/0014-features-before-indicators.md>`_.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability and - optionally, for the session family -
    :mod:`aqrp.sessions`. It consumes :class:`~aqrp.domain.chunks.BarChunk`
    values and knows nothing about where they came from. It may not import
    :mod:`aqrp.indicators`; the dependency runs the other way.

Submodules:
    cache: Computed columns, keyed by what produced them.
    catalogue: The shipped families.
    context: What a feature is allowed to read.
    frame: Named columns and the metadata that makes them readable.
    graph: What has to be computed before what.
    kernels: The vectorised rolling primitives everything is built from.
    pipeline: The one call, and the one record.
    registry: The feature registry and the custom-feature SDK.
    selection: Selection and importance hooks.
    spec: What to compute, from what, with which parameters.
    transforms: Scaling, outliers and missing values.
    validation: Checking a frame before a model sees it.
"""

from __future__ import annotations

# Imported for its side effect as well as its name: every definition in it calls
# `register_feature`, so importing `aqrp.features` is what makes the shipped
# catalogue available. Importing it lazily instead would make `REGISTRY.names()`
# depend on whether anything had built a pipeline yet.
from aqrp.features import catalogue
from aqrp.features.cache import (
    DEFAULT_CACHE_BYTES,
    CacheStatistics,
    FeatureCache,
    cache_key,
)
from aqrp.features.context import FeatureContext, TimeframeView
from aqrp.features.frame import FEATURE_DTYPE, FeatureFrame, FeatureMetadata
from aqrp.features.graph import FeaturePlan, build_graph
from aqrp.features.kernels import (
    autocorrelation,
    cumulative_max,
    cumulative_min,
    cumulative_sum,
    diff,
    ewm_mean,
    ewm_std,
    forward_window,
    percentile_rank,
    rolling_argmax,
    rolling_argmin,
    rolling_correlation,
    rolling_covariance,
    rolling_entropy,
    rolling_kurtosis,
    rolling_max,
    rolling_mean,
    rolling_mean_deviation,
    rolling_median,
    rolling_min,
    rolling_quantile,
    rolling_skewness,
    rolling_slope,
    rolling_std,
    rolling_sum,
    rolling_var,
    rolling_weighted_mean,
    rolling_zscore,
    safe_divide,
    shift,
    wilder_mean,
    windows,
)
from aqrp.features.pipeline import (
    DEFAULT_STREAM_ROWS,
    BuildReport,
    FeaturePipeline,
    FeatureResult,
    PipelineOptions,
)
from aqrp.features.registry import (
    REGISTRY,
    FeatureDefinition,
    FeatureRegistry,
    register_feature,
)
from aqrp.features.selection import (
    FeatureSelector,
    ImportanceScorer,
    Selection,
    combine,
    correlation_selection,
    missingness_selection,
    mutual_information,
    rank_by_importance,
    variance_selection,
)
from aqrp.features.spec import FeatureKind, FeatureSpec
from aqrp.features.transforms import (
    MAD_SCALE,
    MissingPolicy,
    OutlierReport,
    ScalingWindow,
    detect_outliers,
    fill_missing,
    mad_score,
    minmax_scale,
    rank_scale,
    robust_scale,
    standardise,
    winsorize,
)
from aqrp.features.validation import (
    FeatureFinding,
    FeatureValidation,
    FindingSeverity,
    validate_frame,
)

__all__ = [
    "DEFAULT_CACHE_BYTES",
    "DEFAULT_STREAM_ROWS",
    "FEATURE_DTYPE",
    "MAD_SCALE",
    "REGISTRY",
    "BuildReport",
    "CacheStatistics",
    "FeatureCache",
    "FeatureContext",
    "FeatureDefinition",
    "FeatureFinding",
    "FeatureFrame",
    "FeatureKind",
    "FeatureMetadata",
    "FeaturePipeline",
    "FeaturePlan",
    "FeatureRegistry",
    "FeatureResult",
    "FeatureSelector",
    "FeatureSpec",
    "FeatureValidation",
    "FindingSeverity",
    "ImportanceScorer",
    "MissingPolicy",
    "OutlierReport",
    "PipelineOptions",
    "ScalingWindow",
    "Selection",
    "TimeframeView",
    "autocorrelation",
    "build_graph",
    "cache_key",
    "catalogue",
    "combine",
    "correlation_selection",
    "cumulative_max",
    "cumulative_min",
    "cumulative_sum",
    "detect_outliers",
    "diff",
    "ewm_mean",
    "ewm_std",
    "fill_missing",
    "forward_window",
    "mad_score",
    "minmax_scale",
    "missingness_selection",
    "mutual_information",
    "percentile_rank",
    "rank_by_importance",
    "rank_scale",
    "register_feature",
    "robust_scale",
    "rolling_argmax",
    "rolling_argmin",
    "rolling_correlation",
    "rolling_covariance",
    "rolling_entropy",
    "rolling_kurtosis",
    "rolling_max",
    "rolling_mean",
    "rolling_mean_deviation",
    "rolling_median",
    "rolling_min",
    "rolling_quantile",
    "rolling_skewness",
    "rolling_slope",
    "rolling_std",
    "rolling_sum",
    "rolling_var",
    "rolling_weighted_mean",
    "rolling_zscore",
    "safe_divide",
    "shift",
    "standardise",
    "validate_frame",
    "variance_selection",
    "wilder_mean",
    "windows",
    "winsorize",
]
