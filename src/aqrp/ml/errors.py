"""Typed failures the modelling layer raises.

Nine kinds, separated because the correct response to each differs and because one
exception type for all nine would make a caller's typo indistinguishable from a
leakage finding — which is the one distinction that matters most here.

**The specification is wrong.** A model configured with a negative penalty, a task
that does not match the target, an unknown hyperparameter, a feature list naming a
column the dataset does not hold. :class:`ModelSpecError`, raised where the
specification is built, because a specification reaches the model's identity and one
that cannot be resolved would produce an artefact describing a model that does not
exist.

**Information reached the fit that should not have.** :class:`LeakageError`, carrying
the :class:`~aqrp.ml.enums.LeakageKind` and the columns or rows involved. Its own
type, at the top of nothing and catchable on its own, because it is the module's
central promise being enforced rather than a programming mistake: a model fitted on
its own target scores beautifully and the numbers say nothing about that.

**A transformation could not be built or applied.** :class:`TransformError`. Split
from the fit error because a transform that failed on the test partition after
succeeding on the training partition is a data problem in the held-out rows, not a
modelling problem.

**The fit broke.** :class:`FitError`, wrapping whatever the solver raised. A singular
design matrix, a target with one class where two are needed, a solver that did not
converge within its declared iteration ceiling.

**A prediction was asked of something that cannot predict.**
:class:`PredictionError` — an unfitted model, a feature matrix whose columns do not
match the schema the model was fitted against, a probability requested from a model
that does not produce one.

**A metric cannot be computed.** :class:`EvaluationError`, raised only when a caller
asked to be stopped; the default is to *return* a metric marked ``UNDEFINED`` or
``NOT_APPLICABLE``, because an evaluation pass that stops at the first undefined
metric cannot tell you how much of the report is real.

**An artefact could not be written or read.** :class:`ArtifactError` for a document
that is malformed or not canonically serialisable, and
:class:`ArtifactIncompatibleError` for one whose fingerprint does not match its
content or whose engine version this build does not know. The second is the important
one: an artefact edited after it was written is a model that claims to be something
it is not.

**A ceiling was reached.** :class:`ResourceExhaustedError`, carrying the dimension,
the limit and the observed value.

**The layer was asked to do research.** :class:`ForbiddenCapabilityError`. Its own
type, because a caller asking this module to search a hyperparameter space, rank two
models or pick a winner is not making a mistake about the API — they are asking for
something that belongs to a different module, and the message says which.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries a
machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "ArtifactError",
    "ArtifactIncompatibleError",
    "EvaluationError",
    "FitError",
    "ForbiddenCapabilityError",
    "LeakageError",
    "MLError",
    "ModelSpecError",
    "PredictionError",
    "ResourceExhaustedError",
    "TransformError",
]


class MLError(PlatformError):
    """Base class for every failure originating in the modelling layer."""


class ModelSpecError(MLError):
    """A specification cannot be turned into a model.

    A negative regularisation strength, an iteration ceiling below one, a
    hyperparameter the family does not accept, a task that contradicts the target's
    schema, an empty feature list. Raised where the specification is built rather than
    where the fit runs, because a malformed specification discovered at fit time has
    already been fingerprinted and possibly quoted.
    """


class LeakageError(MLError):
    """Information from outside the training partition reached the fit.

    Carries the :class:`~aqrp.ml.enums.LeakageKind` and the columns, partitions or
    rows involved. Raised rather than warned, and raised *before* the solver runs,
    because the failure mode is silent: a model fitted on its own target reports
    excellent accuracy, and no number anywhere in the result says the accuracy is a
    measurement of the target rather than of the market.
    """


class TransformError(MLError):
    """A preprocessing step could not be fitted or applied.

    A standardiser fitted on a constant column, an imputer with no statistic to
    impute, a selector naming a column the matrix does not hold, a transform applied
    to a matrix whose width differs from the one it was fitted on.
    """


class FitError(MLError):
    """The solver could not fit the model.

    A singular design matrix, a target holding one class where the task needs two,
    fewer rows than parameters, a coordinate-descent pass that did not converge within
    its declared ceiling. Distinct from :class:`ModelSpecError` because the
    specification was valid and the *data* refused it.
    """


class PredictionError(MLError):
    """A prediction cannot be produced.

    An unfitted model, a feature matrix whose columns do not match the schema the
    model was fitted against, a probability asked of a model that produces none.
    Column mismatch is checked by name and order rather than by width alone: two
    matrices of equal width holding different columns is exactly the mistake that
    produces confident nonsense.
    """


class EvaluationError(MLError):
    """A metric cannot be computed and the caller asked to be stopped.

    Raised only under an explicit strict flag. The default path returns a
    :class:`~aqrp.ml.evaluation.MetricValue` marked ``UNDEFINED`` or
    ``NOT_APPLICABLE`` with the reason attached, because an evaluation that halts at
    the first undefined metric cannot say how much of the report is real.
    """


class ArtifactError(MLError):
    """A model artefact could not be written or read.

    A payload JSON cannot represent, a document missing a required field, a store that
    could not be reached. An operational or structural problem: distinct from
    :class:`ArtifactIncompatibleError`, which is a research problem.
    """


class ArtifactIncompatibleError(ArtifactError):
    """A stored artefact cannot be trusted or cannot be loaded by this build.

    Raised when the recorded fingerprint does not match the artefact's content, when
    the engine version that wrote it is one this build does not know, or when the
    feature schema it was fitted against does not match the one it is being asked to
    predict on. Refusal is the only safe answer: a model loaded against a different
    feature schema produces numbers that look exactly like real predictions.
    """


class ResourceExhaustedError(MLError):
    """A declared ceiling was reached.

    Carries the :class:`~aqrp.ml.enums.ResourceDimension`, the limit and the observed
    value. Raised before the work rather than during it wherever the size is knowable
    in advance, so that a caller who asked for a fit on a matrix twice their ceiling
    finds out immediately rather than after the allocation.
    """


class ForbiddenCapabilityError(MLError):
    """The modelling layer was asked to perform research rather than computation.

    Raised when a caller asks this module to search a hyperparameter space, enumerate
    configurations, rank two fitted models, select a best one, decide which features
    are worth keeping, or read a trading result. Also raised by
    :func:`~aqrp.ml.guard.verify_no_search_surface` when this package itself has grown
    a callable whose name claims one of those capabilities.

    Its own type, and never folded into :class:`ModelSpecError`, because the two call
    for different responses. A malformed specification is corrected; a request to
    search is *moved* — to the module that does searching and records every candidate
    it tried. The capability that was asked for is in the context so the message can
    say which.
    """
