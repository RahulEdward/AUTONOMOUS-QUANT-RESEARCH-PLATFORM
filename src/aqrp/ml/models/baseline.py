"""The model that learns one number, and the reason every catalogue needs one.

A baseline predicts the same thing for every row: the training target's mean or
median for a regression, its most frequent class for a classification. It cannot be
right about anything in particular.

That is exactly why it is here, and why it is the first model in the catalogue rather
than a curiosity at the end. An R² of 0.02 means nothing on its own; an R² of 0.02
against a mean-baseline's 0.00 on the same held-out rows means the model found
two percent of the variance. A classifier reporting 94% accuracy on a target that is
94% one class has found nothing at all, and the only thing that says so is the
baseline sitting next to it reporting 94%.

**It is a control, not a competitor.** This module does not compare a baseline with
anything — comparing two models is ranking, and nothing in this package ranks. It
produces a number, the caller puts it beside another number, and the caller draws the
conclusion.

**Nothing about it is approximate.** The fit is one pass over the training target; the
prediction is a constant. It is the reference implementation of "deterministic" in this
package: no seed, no iteration, no tolerance.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
from aqrp.ml.errors import FitError, ModelSpecError, PredictionError
from aqrp.ml.models.base import check_matrix, require_rows

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = ["BaselineModel", "FittedBaseline"]

#: How a baseline decides its constant, by task.
STRATEGIES: dict[str, str] = {
    "mean": "the arithmetic mean of the training target",
    "median": "the median of the training target",
    "most_frequent": "the most frequent training class, ties broken by the smaller label",
    "constant": "a value the caller declared, learned from nothing",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class BaselineModel:
    """A model configuration that predicts one learned constant.

    Attributes:
        task: What kind of prediction to make.
        strategy: How to choose the constant. ``mean`` and ``median`` are the
            regression strategies; ``most_frequent`` is the classification one;
            ``constant`` uses :attr:`value` and learns nothing.
        value: The constant, for the ``constant`` strategy.

    Raises:
        ModelSpecError: If the strategy is unknown, or does not suit the task.

    Example:
        >>> model = BaselineModel(task=TaskKind.REGRESSION)
        >>> model.family.value, model.determinism.value
        ('baseline', 'deterministic')
        >>> model.hyperparameters()["strategy"]
        'mean'
    """

    task: TaskKind
    strategy: str = "mean"
    value: float = 0.0

    def __post_init__(self) -> None:
        """Validate the configuration where it is written.

        Raises:
            ModelSpecError: If the strategy is unknown or does not suit the task.
        """
        if self.strategy not in STRATEGIES:
            message = "unknown baseline strategy"
            raise ModelSpecError(
                message,
                context={"strategy": self.strategy, "known": sorted(STRATEGIES)},
            )
        if self.task.is_classification and self.strategy in {"mean", "median"}:
            message = (
                "a classification baseline predicts a class, so the mean or median of "
                "the labels is not a prediction"
            )
            raise ModelSpecError(
                message, context={"task": self.task.value, "strategy": self.strategy}
            )
        if self.task.is_regression and self.strategy == "most_frequent":
            message = "the most-frequent strategy predicts a class, not a quantity"
            raise ModelSpecError(
                message, context={"task": self.task.value, "strategy": self.strategy}
            )

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.BASELINE

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC`` always. One pass over the target, no seed, no iteration.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration.

        Returns:
            The strategy, the constant and **the task**. The task is here rather than
            only on the model because the registry's factory takes it: a resolved
            specification has to rebuild the model it describes, and a classification
            baseline rebuilt as a regression one would predict a mean where a class
            was expected.
        """
        return {"strategy": self.strategy, "task": self.task.value, "value": self.value}

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> FittedBaseline:
        """Learn the constant from the training target.

        Args:
            features: The training design matrix. Read only for its shape: a baseline
                does not use the features, and saying so plainly is more useful than
                pretending to.
            target: The training target vector.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights, honoured by ``mean`` and
                ``most_frequent``.
            seed: Ignored. A baseline draws no random numbers.

        Returns:
            The fitted baseline.

        Raises:
            FitError: If the target holds no finite values.
        """
        del seed
        require_rows(features, target)
        finite = np.isfinite(target)
        if not bool(np.any(finite)):
            message = "the training target holds no finite values"
            raise FitError(message, context={"family": self.family.value})
        values = target[finite]
        sample_weights = weights[finite] if weights is not None else None

        if self.strategy == "constant":
            constant = float(self.value)
        elif self.strategy == "mean":
            constant = float(
                np.average(values, weights=sample_weights)
                if sample_weights is not None and float(np.sum(sample_weights)) > 0.0
                else np.mean(values)
            )
        elif self.strategy == "median":
            constant = float(np.median(values))
        else:
            constant = _most_frequent(values, sample_weights)

        classes = target_schema.classes or (
            tuple(float(item) for item in np.unique(values))
            if target_schema.is_classification
            else ()
        )
        return FittedBaseline(
            task=self.task,
            strategy=self.strategy,
            constant=constant,
            feature_schema=feature_schema,
            target_schema=(
                target_schema.with_classes(classes)
                if target_schema.is_classification and classes
                else target_schema
            ),
            training_rows=int(features.shape[0]),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedBaseline:
    """A baseline with its constant learned.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> model = BaselineModel(task=TaskKind.REGRESSION)
        >>> fitted = model.fit(
        ...     np.zeros((3, 1)),
        ...     np.array([1.0, 2.0, 3.0]),
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> fitted.predict(np.zeros((2, 1))).tolist()
        [2.0, 2.0]
        >>> fitted.explain()["constant"]
        2.0
    """

    task: TaskKind
    strategy: str
    constant: float
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    training_rows: int = 0

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.BASELINE

    def parameters(self) -> dict[str, Any]:
        """Return the fitted state."""
        return {
            "constant": self.constant,
            "strategy": self.strategy,
            "training_rows": self.training_rows,
        }

    def predict(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the learned constant for every row.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            The constant, repeated.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        check_matrix(features, self.feature_schema, family=self.family)
        return np.full(features.shape[0], self.constant, dtype=np.float64)

    def predict_proba(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the class probabilities implied by the constant.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            An array of shape ``(rows, classes)`` placing all mass on the predicted
            class. Degenerate on purpose: a baseline that reported a smooth
            distribution would flatter itself on a calibration metric.

        Raises:
            PredictionError: If the model is not a classifier, or the matrix does not
                match the fitted schema.
        """
        if not self.task.is_classification:
            message = "a regression baseline produces no class probabilities"
            raise PredictionError(message, context={"task": self.task.value})
        check_matrix(features, self.feature_schema, family=self.family)
        classes = self.target_schema.classes
        if not classes:
            message = "the fitted baseline recorded no class labels"
            raise PredictionError(message, context={"family": self.family.value})
        mass = np.zeros((features.shape[0], len(classes)), dtype=np.float64)
        index = int(np.argmin(np.abs(np.asarray(classes) - self.constant)))
        mass[:, index] = 1.0
        return mass

    def explain(self) -> dict[str, Any]:
        """Return the model-native explanation.

        Returns:
            The constant, the strategy that produced it and a standing note that the
            features were not used — which is the whole content of a baseline's
            explanation and is worth stating rather than leaving to be inferred from an
            empty coefficient list.
        """
        return {
            "constant": self.constant,
            "family": self.family.value,
            "note": (
                "a baseline uses no feature; it is the control a real model's numbers "
                "are read against, and it is never compared with one by this module"
            ),
            "strategy": self.strategy,
            "strategy_meaning": STRATEGIES[self.strategy],
        }


def _most_frequent(values: NDArray[np.float64], weights: NDArray[np.float64] | None) -> float:
    """Return the most frequent label, ties broken by the smaller label.

    Args:
        values: The finite training labels.
        weights: Per-observation weights, where supplied.

    Returns:
        The label. The tie-break is deterministic and stated: with two equally frequent
        classes, the smaller label wins, every time, on every machine. An arbitrary
        tie-break would make a baseline's prediction depend on iteration order, which
        is exactly the kind of thing that makes a rerun disagree with a record.
    """
    labels = np.unique(values)
    if weights is None:
        counts = np.array([float(np.sum(values == label)) for label in labels])
    else:
        counts = np.array([float(np.sum(weights[values == label])) for label in labels])
    return float(labels[int(np.argmax(counts))])
