"""What a model is, expressed as protocols a caller can satisfy from outside.

Six protocols and one factory type. They exist so that this package's own catalogue
and a caller's adapter onto a library this platform does not depend on are the same
kind of thing to everything downstream — the pipeline, the artefact, the evaluation.

**The split is between what a model *is* and what a fit *produced*.**
:class:`FittableModel` is a configuration that has not run: it knows its family, its
task and its hyperparameters, and it can be fitted. :class:`Predictor` is the result
of fitting one: it holds parameters, it knows the schema it was fitted against, and it
can predict. Nothing is both. A single object that was sometimes fitted and sometimes
not is the shape that produces "predict on an unfitted model" as a runtime surprise
instead of a type error, and it makes the fitted state impossible to serialise
cleanly.

**A model never sees a dataset.** It sees a matrix and a vector that a caller
assembled and a leakage check cleared. It has no way to reach for more rows, more
columns or a different partition, which is what makes "did this model see the test
set?" answerable by reading the pipeline rather than by auditing the model.

**A model never chooses its own configuration.** There is no ``fit`` overload that
takes a range, a grid, a search budget or a scoring function. A model is handed one
fully specified configuration and fits exactly that. Tuning is a search over
configurations; it belongs to a module that records how many it tried, and
:mod:`aqrp.ml.guard` refuses any surface here that would offer it.

**A model never reports whether it is good.** :class:`Predictor` produces predictions.
Turning predictions into a metric is :mod:`aqrp.ml.evaluation`'s job, and comparing
two models' metrics is nobody's job in this package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = [
    "Classifier",
    "FittableModel",
    "ModelFactory",
    "Predictor",
    "ProbabilisticPredictor",
    "Regressor",
]


@runtime_checkable
class FittableModel(Protocol):
    """A fully specified model configuration that has not been fitted.

    Implemented by every model in this package's catalogue and by any adapter a caller
    writes. Note what is *not* on it: no ``score``, no ``tune``, no ``search``, and no
    way to be handed a range instead of a value.
    """

    @property
    def family(self) -> ModelFamily:
        """Return what kind of arithmetic this model does."""
        ...

    @property
    def task(self) -> TaskKind:
        """Return what kind of prediction this model makes."""
        ...

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC`` for a closed-form or fixed-iteration fit, ``SEEDED``
            when a seed reproduces it, and ``UNKNOWN`` when the model cannot vouch for
            itself — which is the honest answer for an adapter onto somebody else's
            library.
        """
        ...

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration, canonical and JSON-serialisable.

        Returns:
            Every value that decides what the fitted parameters will be. This mapping
            reaches the model's identity, so a hyperparameter omitted here is a
            configuration change that no identifier would notice.
        """
        ...

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> Predictor:
        """Fit exactly this configuration to exactly these observations.

        Args:
            features: The training design matrix, already transformed.
            target: The training target vector.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights, where the caller supplied them.
            seed: The declared seed, for a model that draws random numbers.

        Returns:
            The fitted predictor.

        Raises:
            FitError: If the data cannot support the fit.
            ModelSpecError: If the schemas contradict the configuration.
        """
        ...


@runtime_checkable
class Predictor(Protocol):
    """A fitted model, able to predict and to describe what it learned."""

    @property
    def family(self) -> ModelFamily:
        """Return what kind of arithmetic this model does."""
        ...

    @property
    def task(self) -> TaskKind:
        """Return what kind of prediction this model makes."""
        ...

    @property
    def feature_schema(self) -> FeatureSchema:
        """Return the ordered schema this model was fitted against.

        Returns:
            The schema. Checked on every prediction: a matrix that merely has the right
            *width* is the mistake that produces confident nonsense.
        """
        ...

    @property
    def target_schema(self) -> TargetSchema:
        """Return what this model predicts."""
        ...

    def parameters(self) -> dict[str, Any]:
        """Return the fitted state, canonical and JSON-serialisable.

        Returns:
            Everything needed to reconstruct the model's behaviour. This mapping is
            what the artefact stores and what the artefact identity digests, so a value
            omitted here is a model that cannot be restored.
        """
        ...

    def predict(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Predict for every row of a matrix.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            One prediction per row: a value on the target's scale for a regression, a
            class label for a classification.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        ...

    def explain(self) -> dict[str, Any]:
        """Return model-native explanation metadata.

        Returns:
            Whatever this family exposes about itself without further computation —
            coefficients for a linear model, a structure summary for a tree, the
            learned constant for a baseline. **Never a ranking that changes the
            model**: this is a description of what was fitted, not a recommendation
            about what to fit next.
        """
        ...


@runtime_checkable
class ProbabilisticPredictor(Predictor, Protocol):
    """A fitted classifier that also reports class probabilities."""

    def predict_proba(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the probability of each class, per row.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            An array of shape ``(rows, classes)`` whose rows sum to one, with columns
            in the ascending class order recorded on the target schema.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        ...


@runtime_checkable
class Regressor(FittableModel, Protocol):
    """A model configuration whose task is regression."""


@runtime_checkable
class Classifier(FittableModel, Protocol):
    """A model configuration whose task is classification."""


@runtime_checkable
class ModelFactory(Protocol):
    """Builds a model configuration from a name and a hyperparameter mapping.

    The seam by which a caller adds a model this package does not implement — an
    adapter onto a library the platform does not depend on, or an in-house algorithm.
    A factory is registered by name, so a specification stays a document and survives
    being written to disk.

    It takes a *fully specified* mapping, never a range or a grid: expanding one is a
    search, and a factory that could accept a range would be the shortest route to a
    hidden one.
    """

    def __call__(self, hyperparameters: dict[str, Any]) -> FittableModel:
        """Build one model configuration.

        Args:
            hyperparameters: The fully specified configuration.

        Returns:
            The model.

        Raises:
            ModelSpecError: If the configuration is not one this factory accepts.
        """
        ...
