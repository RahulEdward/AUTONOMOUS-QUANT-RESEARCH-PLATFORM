"""Module 024 - Machine-learning layer.

**Module 024 provides ML infrastructure; it does not do research.**

That sentence is the package. Everything below it is a consequence.

Scope
    Deterministic, leakage-safe supervised learning over caller-supplied datasets and
    caller-supplied specifications: feature and target schemas, temporal validation
    primitives, preprocessing that learns from the training partition alone, a small
    catalogue of models fitted in closed form or by bounded iteration, evaluation that
    says when a number would be meaningless, and immutable artefacts that restore
    without deserialising code.

What it does
    Assembles a design matrix and a target from a Module 017 dataset, recording exactly
    what building them cost in observations. Refuses seven structural forms of leakage
    before a solver runs. Fits transforms on the training partition and applies them
    everywhere. Fits one fully specified model. Measures it on every partition
    separately. Produces an artefact carrying the model identity, the configuration,
    the fitted parameters, both schemas, the transform state, the dataset identity and
    version, the split identity, the seed and the determinism level.

What it does not do
    It does not search a hyperparameter space — no grid, no random, no Bayesian, no
    evolutionary, no successive halving. It does not tune anything. It does not select a
    best model, rank two models, or score them against each other. It does not select
    features, and it never acts on a coefficient or an importance. It does not decide a
    decision threshold from a metric. It does not generate a trading strategy, a trading
    rule or a trading parameter set. It does not read a P&L, a Sharpe ratio or an equity
    curve. It does not run an autonomous loop, and it does not modify a research plan.

    Those refusals are enforced by :mod:`aqrp.ml.guard`, which checks a specification
    before it is fitted, refuses to be handed several results and asked to choose, and
    checks this package's own public surface for a callable claiming a capability it
    must not have.

Where the searching happens
    Module 021. A caller who wants to try eight configurations hands eight
    specifications to the optimiser, which records every candidate it reached — and that
    count is what every multiple-testing correction above it needs. Eight fits this
    module performed in a loop would produce the same eight numbers with no honest trial
    count anywhere.

Boundary
    Layer: **application**.
    Consumes :mod:`aqrp.datasets` and :mod:`aqrp.validation`. It may not import the
    evaluation layers — :mod:`aqrp.engine`, :mod:`aqrp.execution`, :mod:`aqrp.portfolio`,
    :mod:`aqrp.strategies`, :mod:`aqrp.statistics`, :mod:`aqrp.robustness` — because a
    model layer that could read a trading result could be fitted to one; nor
    :mod:`aqrp.optimization`, :mod:`aqrp.experiments`, :mod:`aqrp.research` or any
    package owned by a later module. See the
    ``modelling-computes-and-does-not-search`` boundary in ``architecture.yaml`` and
    ``docs/adr/0034-modelling-computes-and-does-not-search.md``.

See ``docs/ML.md`` for the full account and ``docs/ROADMAP.md`` for this module's
dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.ml.artifact import (
    ArtifactStore,
    FilesystemArtifactStore,
    InMemoryArtifactStore,
    ModelArtifact,
)
from aqrp.ml.budget import ResourceBudget, ResourceLedger, ResourceUsage
from aqrp.ml.cache import DEFAULT_CACHE_ENTRIES, CacheStatistics, FitCache
from aqrp.ml.data import FramePreparation, SupervisedFrame, build_frame
from aqrp.ml.enums import (
    DeterminismLevel,
    FitState,
    LeakageKind,
    MetricStatus,
    MissingValuePolicy,
    ModelFamily,
    ResourceDimension,
    SplitScheme,
    TaskKind,
    TransformKind,
)
from aqrp.ml.errors import (
    ArtifactError,
    ArtifactIncompatibleError,
    EvaluationError,
    FitError,
    ForbiddenCapabilityError,
    LeakageError,
    MLError,
    ModelSpecError,
    PredictionError,
    ResourceExhaustedError,
    TransformError,
)
from aqrp.ml.evaluation import (
    CLASSIFICATION_METRICS,
    PROBABILITY_METRICS,
    REGRESSION_METRICS,
    ConfusionMatrix,
    EvaluationResult,
    MetricValue,
    evaluate,
)
from aqrp.ml.explain import EXPLANATION_NOTE, explain, explain_artifact
from aqrp.ml.folds import (
    Fold,
    FoldPlan,
    chronological_folds,
    expanding_window_folds,
    explicit_folds,
    purge_for,
    rolling_window_folds,
)
from aqrp.ml.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    SEARCH_MODULE,
    check_no_selection,
    check_spec,
    verify_no_search_surface,
)
from aqrp.ml.identity import (
    ARTIFACT_SCHEMA_VERSION,
    ML_ENGINE_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    artifact_identity,
    evaluation_identity,
    feature_schema_identity,
    fit_identity,
    model_spec_identity,
    transform_identity,
)
from aqrp.ml.leakage import LeakageFinding, LeakageReport, check_frames, check_schema
from aqrp.ml.models import (
    BUILTIN_MODELS,
    BaselineModel,
    DecisionTree,
    FittedBaseline,
    FittedLinear,
    FittedLogistic,
    FittedTree,
    LassoRegression,
    LinearRegression,
    LogisticRegression,
    ModelRegistry,
    RidgeRegression,
    TreeNode,
    build_model,
    default_registry,
)
from aqrp.ml.pipeline import STAGES, fit, predict, restore
from aqrp.ml.protocols import (
    Classifier,
    FittableModel,
    ModelFactory,
    Predictor,
    ProbabilisticPredictor,
    Regressor,
)
from aqrp.ml.request import TRAINING_PARTITION, FitRequest, PredictRequest
from aqrp.ml.result import FitResult, PredictionResult
from aqrp.ml.schema import FeatureSchema, TargetSchema
from aqrp.ml.spec import ModelSpec
from aqrp.ml.transforms import (
    Clipper,
    FittedPipeline,
    FittedTransform,
    Imputer,
    MinMaxScaler,
    Selector,
    Standardizer,
    Transformer,
    TransformPipeline,
)

__all__ = [
    "ARTIFACT_SCHEMA_VERSION",
    "BUILTIN_MODELS",
    "CLASSIFICATION_METRICS",
    "DEFAULT_CACHE_ENTRIES",
    "EXPLANATION_NOTE",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "ML_ENGINE_VERSION",
    "PROBABILITY_METRICS",
    "REGRESSION_METRICS",
    "SEARCH_MODULE",
    "STAGES",
    "SUPPORTED_SCHEMA_VERSIONS",
    "TRAINING_PARTITION",
    "ArtifactError",
    "ArtifactIncompatibleError",
    "ArtifactStore",
    "BaselineModel",
    "CacheStatistics",
    "Classifier",
    "Clipper",
    "ConfusionMatrix",
    "DecisionTree",
    "DeterminismLevel",
    "EvaluationError",
    "EvaluationResult",
    "FeatureSchema",
    "FilesystemArtifactStore",
    "FitCache",
    "FitError",
    "FitRequest",
    "FitResult",
    "FitState",
    "FittableModel",
    "FittedBaseline",
    "FittedLinear",
    "FittedLogistic",
    "FittedPipeline",
    "FittedTransform",
    "FittedTree",
    "Fold",
    "FoldPlan",
    "ForbiddenCapabilityError",
    "FramePreparation",
    "Imputer",
    "InMemoryArtifactStore",
    "LassoRegression",
    "LeakageError",
    "LeakageFinding",
    "LeakageKind",
    "LeakageReport",
    "LinearRegression",
    "LogisticRegression",
    "MLError",
    "MetricStatus",
    "MetricValue",
    "MinMaxScaler",
    "MissingValuePolicy",
    "ModelArtifact",
    "ModelFactory",
    "ModelFamily",
    "ModelRegistry",
    "ModelSpec",
    "ModelSpecError",
    "PredictRequest",
    "PredictionError",
    "PredictionResult",
    "Predictor",
    "ProbabilisticPredictor",
    "Regressor",
    "ResourceBudget",
    "ResourceDimension",
    "ResourceExhaustedError",
    "ResourceLedger",
    "ResourceUsage",
    "RidgeRegression",
    "Selector",
    "SplitScheme",
    "Standardizer",
    "SupervisedFrame",
    "TargetSchema",
    "TaskKind",
    "TransformError",
    "TransformKind",
    "TransformPipeline",
    "Transformer",
    "TreeNode",
    "artifact_identity",
    "build_frame",
    "build_model",
    "check_frames",
    "check_no_selection",
    "check_schema",
    "check_spec",
    "chronological_folds",
    "default_registry",
    "evaluate",
    "evaluation_identity",
    "expanding_window_folds",
    "explain",
    "explain_artifact",
    "explicit_folds",
    "feature_schema_identity",
    "fit",
    "fit_identity",
    "model_spec_identity",
    "predict",
    "purge_for",
    "restore",
    "rolling_window_folds",
    "transform_identity",
    "verify_no_search_surface",
]
