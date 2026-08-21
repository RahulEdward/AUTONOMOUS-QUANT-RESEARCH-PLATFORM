"""The closed vocabularies a fitted model is described in.

Nine enumerations. Each names a distinction somebody reading a stored model has to
be able to make from the artefact alone, years later, with the process that fitted
it long gone.

Four absences are as deliberate as the members.

**There is no ``BEST``, no ``SELECTED`` and no ``RECOMMENDED``.** Not in the model
kinds, not in the fit states, not in the metric statuses. This module fits the model
it was handed and reports what it measured; it never forms an opinion about which
model a caller should keep. A vocabulary that could express one would be filled in by
the first caller who wanted a leaderboard, and a leaderboard produced by the layer
that also fits the models is a search whose trial count nobody recorded.

**There is no ``AUTO``.** Not for the task, not for the split scheme, not for the
missing-value policy, not for the seed. Every one of those is asserted by the caller.
A default that filled itself in would be a modelling decision nobody wrote down, and
the whole point of a model identity is that it covers every such decision.

**There is no ``PROFITABLE`` and no ``TRADEABLE``.** Nothing in this package knows
what a trade is. A model kind is a statement about arithmetic, not about money.

**``UNDEFINED`` and ``NOT_APPLICABLE`` are different answers.** A metric that could
not be computed on this data is not the same as a metric that has no meaning for this
task, and collapsing them is how a nonsense number reaches a report.
"""

from __future__ import annotations

import enum

__all__ = [
    "DeterminismLevel",
    "FitState",
    "LeakageKind",
    "MetricStatus",
    "MissingValuePolicy",
    "ModelFamily",
    "ResourceDimension",
    "SplitScheme",
    "TaskKind",
    "TransformKind",
]


class TaskKind(enum.StrEnum):
    """What a model is being asked to predict.

    Declared by the caller and never inferred from the target's values. Inferring it
    is tempting and wrong: a binary target encoded as ``0.0``/``1.0`` is
    indistinguishable from a regression target that happens to take two values, and a
    module that guessed would silently switch which metrics are meaningful.
    """

    REGRESSION = "regression"
    """A real-valued target. The prediction is a number on the target's own scale."""

    BINARY_CLASSIFICATION = "binary_classification"
    """A two-class target. The prediction is a class label, and a probabilistic model
    may also report the probability of the positive class."""

    MULTICLASS_CLASSIFICATION = "multiclass_classification"
    """A target with three or more classes. The prediction is a class label, and a
    probabilistic model may also report one probability per class."""

    @property
    def is_classification(self) -> bool:
        """Return whether the task predicts a class rather than a quantity.

        Example:
            >>> TaskKind.REGRESSION.is_classification
            False
            >>> TaskKind.BINARY_CLASSIFICATION.is_classification
            True
        """
        return self in {
            TaskKind.BINARY_CLASSIFICATION,
            TaskKind.MULTICLASS_CLASSIFICATION,
        }

    @property
    def is_regression(self) -> bool:
        """Return whether the task predicts a quantity rather than a class."""
        return self is TaskKind.REGRESSION


class ModelFamily(enum.StrEnum):
    """What kind of arithmetic a model does.

    A closed vocabulary rather than a free string, because the family reaches the
    model's identity and because it decides which explanation primitives are
    model-native: a linear model has coefficients, a tree has a structure, and a
    baseline has neither.

    Deliberately short. This module ships a small, reliable catalogue rather than a
    large one; a caller who needs a different algorithm implements the protocol and
    registers it, and ``EXTERNAL`` is the honest label for what they registered.
    """

    BASELINE = "baseline"
    """Predicts a constant learned from the training target and nothing else. The
    control every other model is read against, and the one that makes an
    unimpressive result legible."""

    LINEAR = "linear"
    """A linear function of the features, fitted by least squares with an optional
    penalty. Coefficients are the explanation."""

    LOGISTIC = "logistic"
    """A linear function passed through a logistic link, fitted by iteratively
    reweighted least squares. Coefficients are the explanation, on the log-odds
    scale."""

    TREE = "tree"
    """A depth-limited binary decision tree over axis-aligned splits. The structure
    is the explanation."""

    EXTERNAL = "external"
    """A model this package did not implement, reached through the caller's own
    adapter. Honest about being one: nothing in this module can vouch for its
    determinism, and the artefact says so."""

    @property
    def has_coefficients(self) -> bool:
        """Return whether the family exposes per-feature coefficients."""
        return self in {ModelFamily.LINEAR, ModelFamily.LOGISTIC}


class FitState(enum.StrEnum):
    """Where one fit stands.

    Four states, and the two endings are kept apart because the correct response
    differs: a fit that *refused* had unusable inputs and must be re-specified, and a
    fit that *failed* broke and may be retried.
    """

    UNFITTED = "unfitted"
    """Specified and not yet fitted. A model in this state refuses to predict."""

    FITTED = "fitted"
    """Fitted, with recorded parameters. The only state in which a prediction is
    permitted."""

    REFUSED = "refused"
    """Not fitted, because the inputs could not be accepted - a leakage finding, a
    singular design matrix, a target with one class, a budget already exhausted.
    Carries the reason."""

    FAILED = "failed"
    """Fitting was attempted and broke. Carries the reason."""

    @property
    def can_predict(self) -> bool:
        """Return whether a model in this state may produce a prediction."""
        return self is FitState.FITTED

    @property
    def requires_reason(self) -> bool:
        """Return whether entering this state must carry an explanation.

        Returns:
            ``True`` for ``REFUSED`` and ``FAILED``. An unexplained refusal is
            indistinguishable from a lost result once the process has exited.
        """
        return self in {FitState.REFUSED, FitState.FAILED}


class MetricStatus(enum.StrEnum):
    """Whether an evaluation metric produced a number, and why not when it did not.

    Three members, and the distinction between the last two is the point of the
    enumeration. Returning ``0.0`` for a metric that could not be computed, or for one
    that has no meaning for the task, is how a nonsense number reaches a report and
    stays there.
    """

    DEFINED = "defined"
    """The metric was computed and the value is meaningful."""

    UNDEFINED = "undefined"
    """The metric applies to this task but could not be computed on this data - an
    empty sample, a zero-variance target for R², a single class present for ROC-AUC,
    a zero denominator for MAPE. The reason is recorded."""

    NOT_APPLICABLE = "not_applicable"
    """The metric has no meaning for this task at all - precision on a regression, R²
    on a classification. Distinct from ``UNDEFINED`` because the remedy is different:
    one is a data problem, the other is a category error."""

    @property
    def has_value(self) -> bool:
        """Return whether a numeric value accompanies this status."""
        return self is MetricStatus.DEFINED


class TransformKind(enum.StrEnum):
    """What a preprocessing step does to a feature matrix.

    Every member is a transformation whose parameters are *learned from the training
    partition and applied unchanged to the others*. That is the whole discipline of
    :mod:`aqrp.ml.transforms`, and a kind that could not honour it does not belong in
    this list.
    """

    STANDARDIZE = "standardize"
    """Subtract the training mean and divide by the training standard deviation."""

    MINMAX = "minmax"
    """Rescale to a declared range using the training minimum and maximum."""

    IMPUTE = "impute"
    """Replace missing values with a statistic of the training partition."""

    CLIP = "clip"
    """Bound values to training quantiles, so a single outlier in the test partition
    cannot dominate a linear fit."""

    SELECT = "select"
    """Keep exactly the feature columns the caller named. **Selection, never
    search**: the names come from the specification, and nothing in this module
    computes which features are worth keeping."""


class MissingValuePolicy(enum.StrEnum):
    """What happens to a row or a value the data does not have.

    There is no ``AUTO`` and no silent default. Whichever member a specification
    names, the effect on the observation count is recorded, because a fit whose
    training set quietly lost a third of its rows is a different study from one that
    did not.
    """

    REFUSE = "refuse"
    """Refuse the fit if any required value is missing. The strictest policy and the
    right one when a hole means the pipeline upstream is broken."""

    DROP_ROWS = "drop_rows"
    """Drop every row holding a missing feature or target, and record how many. A
    dropped row is never silently dropped: the count reaches the fit result and the
    artefact."""

    IMPUTE = "impute"
    """Replace missing feature values using a fitted
    :class:`~aqrp.ml.transforms.Imputer`. Requires an imputing transform in the
    pipeline; a policy that named imputation with nothing to do it is refused."""


class SplitScheme(enum.StrEnum):
    """How a caller divided time into folds.

    Three members, all chronological, and the absence is the important part: **there
    is no random K-fold here.** A financial time series is neither independent nor
    identically distributed, and a random fold puts tomorrow in the training set and
    today in the test set. A caller who genuinely wants random folds builds the index
    arrays themselves and says so; this module will not offer it as a default, because
    a default is what people accept.
    """

    CHRONOLOGICAL = "chronological"
    """One split at a declared point in time: everything before it trains, everything
    after it tests."""

    EXPANDING_WINDOW = "expanding_window"
    """Successive folds whose training window starts at the same point and grows. The
    usual choice when more history is expected to help."""

    ROLLING_WINDOW = "rolling_window"
    """Successive folds whose training window is a fixed length and moves forward. The
    usual choice when the relationship is expected to drift."""


class DeterminismLevel(enum.StrEnum):
    """How reproducible a fitted model actually is.

    Recorded on every artefact, and never assumed. A model this package implemented in
    closed form is deterministic and says so; a model reached through a caller's
    adapter is ``UNKNOWN`` unless the caller asserts otherwise, because nothing here
    can vouch for somebody else's library.
    """

    DETERMINISTIC = "deterministic"
    """The same inputs produce bit-identical parameters on this build. True of every
    model in this package's catalogue: each is either closed-form or a fixed-iteration
    scheme over a fixed ordering."""

    SEEDED = "seeded"
    """The fit draws random numbers, and the same seed reproduces the same
    parameters."""

    UNKNOWN = "unknown"
    """The fit's reproducibility cannot be established from here - typically an
    external adapter. Reported honestly rather than assumed, because a model labelled
    reproducible that is not is worse than one labelled unknown."""

    @property
    def is_reproducible(self) -> bool:
        """Return whether a rerun is expected to reproduce the parameters."""
        return self in {DeterminismLevel.DETERMINISTIC, DeterminismLevel.SEEDED}


class LeakageKind(enum.StrEnum):
    """A way information from outside the training partition can reach a fit.

    Every member is refused structurally by :mod:`aqrp.ml.leakage` rather than warned
    about, because each one produces a model whose measured accuracy is a measurement
    of its own target and there is nothing in the resulting numbers to say so.
    """

    TARGET_IN_FEATURES = "target_in_features"
    """The target column, or a column derived from it, appears among the features."""

    FORWARD_LOOKING_FEATURE = "forward_looking_feature"
    """A feature carries Module 017's ``LABEL`` role, or a positive horizon, and is
    therefore knowable only after the instant its row describes."""

    PARTITION_OVERLAP = "partition_overlap"
    """Two partitions share a row."""

    TEMPORAL_DISORDER = "temporal_disorder"
    """A partition's rows are not in ascending time order, or a training partition
    ends after a test partition begins."""

    TRANSFORM_FITTED_ON_HELD_OUT = "transform_fitted_on_held_out"
    """A preprocessing step learned its parameters from rows outside the training
    partition."""

    TEST_LABELS_READ = "test_labels_read"
    """A held-out partition's target values were read while fitting."""

    INSUFFICIENT_PURGE = "insufficient_purge"
    """The gap between partitions is narrower than the target's horizon, so a
    training row's label overlaps a test row's window."""


class ResourceDimension(enum.StrEnum):
    """Which declared ceiling a fit reached.

    Named rather than free text so that a caller can branch on it. Every dimension
    counts *work*: there is no ceiling here expressed in terms of a result, because a
    budget that could read an outcome is a stopping rule fitted to it.
    """

    SAMPLES = "samples"
    """Training rows."""

    FEATURES = "features"
    """Feature columns."""

    CELLS = "cells"
    """Rows times columns - the size of the design matrix, which is what actually
    bounds memory."""

    PARAMETERS = "parameters"
    """Fitted parameters, which bounds the stored artefact."""

    ITERATIONS = "iterations"
    """Solver iterations, for the fits that iterate."""

    WALL_CLOCK = "wall_clock"
    """Elapsed seconds. The one dimension read from a clock, and therefore the one
    that reaches no identity."""
