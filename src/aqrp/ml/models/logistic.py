"""Logistic regression, by iteratively reweighted least squares.

One model: a linear function of the features passed through a logistic link, fitted by
Newton-Raphson in its IRLS form. Binary only. Multiclass is deferred rather than
approximated — see the note at the bottom of :class:`LogisticRegression`.

**The solver is deterministic and bounded.** IRLS starts from a zero coefficient
vector, takes a fixed sequence of Newton steps, and stops at a declared tolerance or a
declared iteration ceiling, whichever comes first. Which one it stopped at is recorded
on the fitted model. There is no line search, no random restart and no adaptive step
size, because each of those makes the trajectory depend on something the artefact does
not record.

**Separation is refused rather than run into.** When the classes are perfectly
separable, the likelihood has no maximum: coefficients diverge, the solver runs to its
ceiling, and the resulting probabilities are all 0 or 1. A ridge penalty makes the
problem well-posed again, so a fit that detects divergence says so and names the
remedy instead of returning a model whose confidence is an artefact of the geometry.

**The probability is the model's output; the class label is a threshold applied to
it.** The threshold is a declared hyperparameter, defaulting to 0.5, and it is part of
the model's identity. It is *not* tuned: choosing a threshold by looking at what it
does to a metric is a one-dimensional search, and a search that nothing recorded is
exactly what this package refuses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
from aqrp.ml.errors import FitError, ModelSpecError, PredictionError
from aqrp.ml.models.base import add_intercept, check_matrix, finite_or_refuse, require_rows

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = ["DEFAULT_MAX_ITERATIONS", "FittedLogistic", "LogisticRegression"]

#: How many Newton steps a fit may take. A ceiling, not a convergence promise.
DEFAULT_MAX_ITERATIONS = 100

#: The coefficient change below which the fit is considered settled.
DEFAULT_TOLERANCE = 1e-8

#: A coefficient norm above this is treated as divergence rather than a fit. Perfectly
#: separable classes send the maximum-likelihood coefficients to infinity, and a model
#: that returned them would report certainty it has not earned.
DIVERGENCE_NORM = 1e8

#: A fit whose every training probability is at least this close to the truth has
#: separated the classes perfectly. Checked after the loop as well as during it,
#: because separation does not always drive the coefficients past
#: :data:`DIVERGENCE_NORM` within the iteration ceiling - it simply stops converging,
#: and a non-converged fit returned as though it were finished is a model reporting
#: certainty it has not earned.
SEPARATION_MARGIN = 1e-6

#: The smallest weight IRLS will use. Below it the Hessian is numerically singular and
#: the Newton step is noise.
WEIGHT_FLOOR = 1e-10


@dataclass(frozen=True, slots=True, kw_only=True)
class LogisticRegression:
    """Binary logistic regression with an optional L2 penalty.

    Attributes:
        alpha: The L2 penalty strength. Zero is permitted; a positive value is what
            makes a separable problem well-posed.
        fit_intercept: Whether to fit an unpenalised constant term.
        threshold: The probability above which the positive class is predicted. A
            **declared** hyperparameter, part of the model's identity, and never tuned
            by this module — choosing it by what it does to a metric is a search.
        max_iterations: How many Newton steps at most.
        tolerance: The largest coefficient change that counts as settled.

    Raises:
        ModelSpecError: If any value is unusable.

    Example:
        >>> model = LogisticRegression()
        >>> model.family.value, model.task.value
        ('logistic', 'binary_classification')
        >>> model.hyperparameters()["threshold"]
        0.5
    """

    alpha: float = 0.0
    fit_intercept: bool = True
    threshold: float = 0.5
    max_iterations: int = DEFAULT_MAX_ITERATIONS
    tolerance: float = DEFAULT_TOLERANCE

    def __post_init__(self) -> None:
        """Validate the configuration.

        Raises:
            ModelSpecError: If any value is unusable.
        """
        if not np.isfinite(self.alpha) or self.alpha < 0.0:
            message = "an L2 penalty must be a finite, non-negative number"
            raise ModelSpecError(message, context={"field": "alpha", "value": self.alpha})
        if not 0.0 < self.threshold < 1.0:
            message = "a decision threshold lies strictly between 0 and 1"
            raise ModelSpecError(message, context={"field": "threshold", "value": self.threshold})
        if self.max_iterations < 1:
            message = "an iteration ceiling starts at 1"
            raise ModelSpecError(
                message, context={"field": "max_iterations", "value": self.max_iterations}
            )
        if not self.tolerance > 0.0:
            message = "a convergence tolerance must be positive"
            raise ModelSpecError(message, context={"field": "tolerance", "value": self.tolerance})

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LOGISTIC

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs.

        Returns:
            ``BINARY_CLASSIFICATION`` always. Multiclass is not approximated here — a
            one-vs-rest wrapper would fit several models and combine them, and a
            module that quietly fitted three models when asked for one would make the
            fit count in a budget wrong.
        """
        return TaskKind.BINARY_CLASSIFICATION

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC``. IRLS from a zero start, with a fixed step rule and a
            bounded iteration count, is a function of its inputs.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {
            "alpha": self.alpha,
            "fit_intercept": self.fit_intercept,
            "max_iterations": self.max_iterations,
            "threshold": self.threshold,
            "tolerance": self.tolerance,
        }

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> FittedLogistic:
        """Fit by iteratively reweighted least squares.

        Args:
            features: The training design matrix.
            target: The training target, holding exactly two distinct values.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights.
            seed: Ignored. Nothing here is random.

        Returns:
            The fitted model, recording the class labels it saw, how many Newton steps
            it took, and whether it settled.

        Raises:
            FitError: If the target does not hold exactly two classes, if a value is
                not finite, if the Hessian is singular, or if the coefficients diverge
                — which means the classes are separable and a penalty is needed.
        """
        del seed
        require_rows(features, target)
        finite_or_refuse(features, what="design matrix")
        finite_or_refuse(target, what="target")

        classes = np.unique(target)
        expected_classes = 2
        if classes.size != expected_classes:
            message = "binary logistic regression needs exactly two classes in the training target"
            raise FitError(
                message,
                context={
                    "classes": [float(item) for item in classes],
                    "count": int(classes.size),
                },
            )
        positive = float(classes[1])
        outcome = (target == positive).astype(np.float64)

        design = add_intercept(features) if self.fit_intercept else features.astype(np.float64)
        sample_weights = (
            weights.astype(np.float64)
            if weights is not None
            else np.ones(design.shape[0], dtype=np.float64)
        )
        coefficients, iterations, converged = _irls(
            design,
            outcome,
            sample_weights,
            alpha=self.alpha,
            fit_intercept=self.fit_intercept,
            max_iterations=self.max_iterations,
            tolerance=self.tolerance,
        )

        intercept = float(coefficients[0]) if self.fit_intercept else 0.0
        slopes = coefficients[1:] if self.fit_intercept else coefficients
        return FittedLogistic(
            coefficients=tuple(float(value) for value in slopes),
            intercept=intercept,
            threshold=self.threshold,
            feature_schema=feature_schema,
            target_schema=target_schema.with_classes([float(item) for item in classes]),
            hyperparameters_used=self.hyperparameters(),
            training_rows=int(features.shape[0]),
            iterations=iterations,
            converged=converged,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedLogistic:
    """A logistic model with its coefficients fitted.

    Attributes:
        coefficients: One per feature, in schema order, on the log-odds scale.
        intercept: The constant term on the log-odds scale.
        threshold: The probability above which the positive class is predicted.
        feature_schema: The schema the model was fitted against.
        target_schema: What it predicts, carrying the two class labels in ascending
            order — the second is the positive class.
        hyperparameters_used: The configuration that produced it.
        training_rows: How many observations it saw.
        iterations: How many Newton steps it took.
        converged: Whether it settled within the tolerance.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> rows = np.array([[-2.0], [-1.0], [1.0], [2.0]])
        >>> labels = np.array([0.0, 0.0, 1.0, 1.0])
        >>> fitted = LogisticRegression(alpha=1.0).fit(
        ...     rows,
        ...     labels,
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="up", task=TaskKind.BINARY_CLASSIFICATION),
        ... )
        >>> fitted.predict(np.array([[-3.0], [3.0]])).tolist()
        [0.0, 1.0]
        >>> bool(fitted.predict_proba(np.array([[3.0]]))[0, 1] > 0.5)
        True
    """

    coefficients: tuple[float, ...]
    intercept: float
    threshold: float
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    hyperparameters_used: dict[str, Any]
    training_rows: int = 0
    iterations: int = 0
    converged: bool = True

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LOGISTIC

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs."""
        return TaskKind.BINARY_CLASSIFICATION

    def parameters(self) -> dict[str, Any]:
        """Return the fitted state."""
        return {
            "classes": list(self.target_schema.classes),
            "coefficients": list(self.coefficients),
            "converged": self.converged,
            "hyperparameters": dict(sorted(self.hyperparameters_used.items())),
            "intercept": self.intercept,
            "iterations": self.iterations,
            "threshold": self.threshold,
            "training_rows": self.training_rows,
        }

    def decision_function(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the log-odds of the positive class, per row.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            The linear predictor, before the logistic link.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        check_matrix(features, self.feature_schema, family=self.family)
        return features @ np.asarray(self.coefficients, dtype=np.float64) + self.intercept

    def predict_proba(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the probability of each class, per row.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            An array of shape ``(rows, 2)``: the negative class in column 0 and the
            positive class in column 1, matching the ascending class order recorded on
            the target schema.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        positive = _sigmoid(self.decision_function(features))
        return np.column_stack([1.0 - positive, positive])

    def predict(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the predicted class label, per row.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            The class labels, applying the declared threshold to the positive-class
            probability.

        Raises:
            PredictionError: If the matrix does not match the fitted schema, or the
                model recorded no class labels.
        """
        classes = self.target_schema.classes
        expected_classes = 2
        if len(classes) != expected_classes:
            message = "the fitted model did not record two class labels"
            raise PredictionError(message, context={"classes": [float(item) for item in classes]})
        positive = self.predict_proba(features)[:, 1]
        return np.where(positive >= self.threshold, classes[1], classes[0]).astype(np.float64)

    def explain(self) -> dict[str, Any]:
        """Return the model-native explanation.

        Returns:
            The coefficient on each named feature, on the **log-odds** scale, plus the
            intercept, the threshold and the class labels. The scale is stated because a
            log-odds coefficient is not a probability change and reading it as one is
            the most common misinterpretation of a logistic fit.
        """
        return {
            "classes": list(self.target_schema.classes),
            "coefficients_log_odds": dict(
                zip(self.feature_schema.names, self.coefficients, strict=True)
            ),
            "family": self.family.value,
            "intercept_log_odds": self.intercept,
            "note": (
                "coefficients are on the log-odds scale, not the probability scale; "
                "this module neither converts nor ranks them"
            ),
            "threshold": self.threshold,
        }


def _sigmoid(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the logistic function, computed without overflowing.

    Args:
        values: The linear predictor.

    Returns:
        The probabilities. Evaluated piecewise on the sign so that a large negative
        input does not overflow ``exp`` — the naive form raises a warning and returns
        ``nan`` for inputs below about -745, which a fitted model reaches easily on
        well-separated data.
    """
    output = np.empty_like(values, dtype=np.float64)
    positive = values >= 0
    output[positive] = 1.0 / (1.0 + np.exp(-values[positive]))
    exponential = np.exp(values[~positive])
    output[~positive] = exponential / (1.0 + exponential)
    return output


def _irls(
    design: NDArray[np.float64],
    outcome: NDArray[np.float64],
    weights: NDArray[np.float64],
    *,
    alpha: float,
    fit_intercept: bool,
    max_iterations: int,
    tolerance: float,
) -> tuple[NDArray[np.float64], int, bool]:
    """Run iteratively reweighted least squares from a zero start.

    Args:
        design: The design matrix, intercept column leading where fitted.
        outcome: The binary outcome, 0 or 1.
        weights: Per-observation sample weights.
        alpha: The L2 penalty strength.
        fit_intercept: Whether the leading column is an unpenalised intercept.
        max_iterations: The step ceiling.
        tolerance: The largest coefficient change that counts as settled.

    Returns:
        The coefficients, how many steps were taken, and whether it settled.

    Raises:
        FitError: If the Hessian is singular, or the coefficients diverge — which means
            the classes are perfectly separable and the likelihood has no maximum.
    """
    width = design.shape[1]
    coefficients = np.zeros(width, dtype=np.float64)
    penalty = np.eye(width, dtype=np.float64) * alpha
    if fit_intercept:
        penalty[0, 0] = 0.0

    iterations = 0
    for _ in range(max_iterations):
        iterations += 1
        probabilities = _sigmoid(design @ coefficients)
        variance = np.maximum(probabilities * (1.0 - probabilities), WEIGHT_FLOOR) * weights
        gradient = design.T @ (weights * (outcome - probabilities)) - penalty @ coefficients
        hessian = design.T @ (design * variance[:, None]) + penalty
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError as error:
            message = (
                "the logistic Hessian is singular; the features are collinear, or the "
                "classes are separable and need a positive alpha"
            )
            raise FitError(
                message, context={"alpha": alpha, "width": width}, cause=error
            ) from error
        coefficients = coefficients + step
        if float(np.max(np.abs(coefficients))) > DIVERGENCE_NORM:
            message = (
                "the logistic coefficients diverged; the classes are perfectly "
                "separable, so the likelihood has no maximum - declare a positive alpha"
            )
            raise FitError(
                message,
                context={"alpha": alpha, "iterations": iterations},
            )
        if float(np.max(np.abs(step))) < tolerance:
            return coefficients, iterations, True

    _refuse_if_separable(design, outcome, coefficients, alpha=alpha, iterations=iterations)
    return coefficients, iterations, False


def _refuse_if_separable(
    design: NDArray[np.float64],
    outcome: NDArray[np.float64],
    coefficients: NDArray[np.float64],
    *,
    alpha: float,
    iterations: int,
) -> None:
    """Refuse a non-converged fit that has separated the classes perfectly.

    Args:
        design: The design matrix.
        outcome: The binary outcome.
        coefficients: Where the solver stopped.
        alpha: The declared penalty, for the message.
        iterations: How many steps were taken.

    Raises:
        FitError: If every training observation is predicted correctly with a
            probability within :data:`SEPARATION_MARGIN` of certainty. The likelihood
            then has no maximum, the coefficients are on their way to infinity, and the
            model would report certainty that is a property of the geometry rather than
            of the evidence. A positive ``alpha`` makes the problem well-posed again,
            and the message says so.
    """
    probabilities = _sigmoid(design @ coefficients)
    truth = np.where(outcome == 1.0, probabilities, 1.0 - probabilities)
    if float(np.min(truth)) >= 1.0 - SEPARATION_MARGIN:
        message = (
            "the classes are perfectly separable, so the likelihood has no maximum and "
            "the coefficients are diverging - declare a positive alpha to make the "
            "problem well-posed"
        )
        raise FitError(
            message,
            context={
                "alpha": alpha,
                "iterations": iterations,
                "min_correct_probability": float(np.min(truth)),
            },
        )
