"""Least squares, with and without a penalty.

Three configurations of one idea: predict the target as a weighted sum of the
features. :class:`LinearRegression` fits the weights by ordinary least squares,
:class:`RidgeRegression` adds an L2 penalty, and :class:`LassoRegression` adds an L1
penalty and therefore drives some weights to exactly zero.

**The solvers are chosen for determinism, not for speed.** OLS and ridge are solved by
`numpy.linalg.lstsq` and by the penalised normal equations respectively — both closed
form, both bit-reproducible for a given build. Lasso has no closed form, so it is
cyclic coordinate descent over the features **in schema order**, for a bounded number
of passes, with a declared tolerance. Fixed order and a fixed ceiling are what make it
deterministic; a solver that visited features in a random order, or ran "until
converged", would produce a different model on a different machine and nothing in the
artefact would say so.

**A lasso zero is not feature selection.** The penalty is a caller-declared number; the
weights that land on zero are a consequence of it. This module does not read those
zeros, act on them, or propose a smaller feature set from them — that would be
selecting features from a fitted result, which is a search over subsets. The zeros are
reported in :meth:`FittedLinear.explain` as a fact about the fit, and what a caller
does with the fact is the caller's business.

**Scaling is the caller's responsibility and the docstring says so.** A penalty is
applied to coefficients on whatever scale the features arrive in, so a ridge fit on
unstandardised columns penalises the column measured in basis points far more than the
one measured in units. This module will not standardise on a caller's behalf, because a
transform that appeared by itself would not be in the transform identity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
from aqrp.ml.errors import FitError, ModelSpecError
from aqrp.ml.models.base import add_intercept, check_matrix, finite_or_refuse, require_rows

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = [
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_TOLERANCE",
    "FittedLinear",
    "LassoRegression",
    "LinearRegression",
    "RidgeRegression",
]

#: How many coordinate-descent passes a lasso fit may make. A ceiling rather than a
#: convergence promise: the fit stops at the tolerance or here, whichever comes first,
#: and records which. "Run until converged" is not a reproducible instruction.
DEFAULT_MAX_ITERATIONS = 1_000

#: The coefficient change below which a coordinate-descent pass is considered settled.
DEFAULT_TOLERANCE = 1e-8


@dataclass(frozen=True, slots=True, kw_only=True)
class LinearRegression:
    """Ordinary least squares.

    Attributes:
        fit_intercept: Whether to fit an unpenalised constant term.

    Example:
        >>> LinearRegression().family.value
        'linear'
        >>> LinearRegression().determinism.value
        'deterministic'
    """

    fit_intercept: bool = True

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LINEAR

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs."""
        return TaskKind.REGRESSION

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC``: a least-squares solution is closed form.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration.

        Returns:
            Only the values a caller set, so the mapping round-trips through the
            registry's factory. The penalty *kind* is deliberately absent: the model
            name already distinguishes ordinary least squares from ridge from lasso,
            and a descriptive field that is not a constructor argument would make a
            resolved specification impossible to rebuild.
        """
        return {"fit_intercept": self.fit_intercept}

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> FittedLinear:
        """Solve the least-squares problem.

        Args:
            features: The training design matrix.
            target: The training target.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights. Applied as the square root of the
                weight to both sides, which is the standard reduction of weighted least
                squares to the ordinary problem.
            seed: Ignored. The solution is closed form.

        Returns:
            The fitted model.

        Raises:
            FitError: If there are too few rows, if a value is not finite, or if the
                design matrix is rank-deficient enough that the solution is not
                determined.
        """
        del seed
        design, values = _prepare(
            features, target, weights=weights, fit_intercept=self.fit_intercept
        )
        solution, _, rank, _ = np.linalg.lstsq(design, values, rcond=None)
        _check_rank(int(rank), design)
        return _fitted(self, solution, feature_schema, target_schema, features, iterations=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class RidgeRegression:
    """Least squares with an L2 penalty on the coefficients.

    Attributes:
        alpha: The penalty strength. Zero is permitted and reduces the fit to ordinary
            least squares; the model still reports itself as a ridge, because what the
            caller declared is part of the specification.
        fit_intercept: Whether to fit an unpenalised constant term. The intercept is
            never penalised — penalising it would make the fit depend on where the
            target's zero happens to be.

    Raises:
        ModelSpecError: If the penalty is negative or not finite.

    Example:
        >>> RidgeRegression(alpha=1.0).hyperparameters()["alpha"]
        1.0
    """

    alpha: float = 1.0
    fit_intercept: bool = True

    def __post_init__(self) -> None:
        """Validate the penalty.

        Raises:
            ModelSpecError: If it is negative or not finite.
        """
        _check_alpha(self.alpha)

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LINEAR

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs."""
        return TaskKind.REGRESSION

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC``: the penalised normal equations are closed form.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {"alpha": self.alpha, "fit_intercept": self.fit_intercept}

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> FittedLinear:
        """Solve the penalised normal equations.

        Args:
            features: The training design matrix.
            target: The training target.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights.
            seed: Ignored. The solution is closed form.

        Returns:
            The fitted model.

        Raises:
            FitError: If there are too few rows, a value is not finite, or the
                penalised system is singular — which for a positive penalty means the
                penalty itself is degenerate rather than the data.
        """
        del seed
        design, values = _prepare(
            features, target, weights=weights, fit_intercept=self.fit_intercept
        )
        width = design.shape[1]
        penalty = np.eye(width, dtype=np.float64) * self.alpha
        if self.fit_intercept:
            penalty[0, 0] = 0.0
        try:
            solution = np.linalg.solve(design.T @ design + penalty, design.T @ values)
        except np.linalg.LinAlgError as error:
            message = "the penalised system is singular"
            raise FitError(
                message, context={"alpha": self.alpha, "width": width}, cause=error
            ) from error
        return _fitted(self, solution, feature_schema, target_schema, features, iterations=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class LassoRegression:
    """Least squares with an L1 penalty, by cyclic coordinate descent.

    Attributes:
        alpha: The penalty strength.
        fit_intercept: Whether to fit an unpenalised constant term.
        max_iterations: How many full passes over the features to make at most. A
            **ceiling**, not a convergence promise: the fit stops here or at the
            tolerance, and :meth:`FittedLinear.explain` records which.
        tolerance: The largest coefficient change that counts as settled.

    Raises:
        ModelSpecError: If the penalty is negative, the ceiling is below one, or the
            tolerance is not positive.

    Example:
        >>> LassoRegression(alpha=0.1).hyperparameters()["alpha"]
        0.1
    """

    alpha: float = 1.0
    fit_intercept: bool = True
    max_iterations: int = DEFAULT_MAX_ITERATIONS
    tolerance: float = DEFAULT_TOLERANCE

    def __post_init__(self) -> None:
        """Validate the configuration.

        Raises:
            ModelSpecError: If any value is unusable.
        """
        _check_alpha(self.alpha)
        if self.max_iterations < 1:
            message = "an iteration ceiling starts at 1"
            raise ModelSpecError(
                message,
                context={"field": "max_iterations", "value": self.max_iterations},
            )
        if not self.tolerance > 0.0:
            message = "a convergence tolerance must be positive"
            raise ModelSpecError(message, context={"field": "tolerance", "value": self.tolerance})

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LINEAR

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs."""
        return TaskKind.REGRESSION

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC``. Coordinate descent has no closed form, but this
            implementation visits the features in **schema order** for a **bounded**
            number of passes from a **zero** start, so the whole trajectory is a
            function of the inputs. There is no seed because there is nothing random.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {
            "alpha": self.alpha,
            "fit_intercept": self.fit_intercept,
            "max_iterations": self.max_iterations,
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
    ) -> FittedLinear:
        """Fit by cyclic coordinate descent in schema order.

        Args:
            features: The training design matrix.
            target: The training target.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Per-observation sample weights.
            seed: Ignored. Nothing here is random.

        Returns:
            The fitted model, recording how many passes it took and whether it settled
            within the tolerance or stopped at the ceiling.

        Raises:
            FitError: If there are too few rows or a value is not finite.
        """
        del seed
        design, values = _prepare(
            features, target, weights=weights, fit_intercept=self.fit_intercept
        )
        rows, width = design.shape
        coefficients = np.zeros(width, dtype=np.float64)
        norms = np.sum(design**2, axis=0)
        residual = values - design @ coefficients
        iterations = 0
        converged = False

        for _ in range(self.max_iterations):
            iterations += 1
            largest_change = 0.0
            for column in range(width):
                if norms[column] <= 0.0:
                    continue
                previous = coefficients[column]
                rho = float(design[:, column] @ residual) + norms[column] * previous
                if self.fit_intercept and column == 0:
                    updated = rho / norms[column]
                else:
                    updated = _soft_threshold(rho, self.alpha * rows) / norms[column]
                if updated != previous:
                    residual -= design[:, column] * (updated - previous)
                    coefficients[column] = updated
                    largest_change = max(largest_change, abs(updated - previous))
            if largest_change < self.tolerance:
                converged = True
                break

        return _fitted(
            self,
            coefficients,
            feature_schema,
            target_schema,
            features,
            iterations=iterations,
            converged=converged,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedLinear:
    """A linear model with its coefficients fitted.

    Attributes:
        coefficients: One per feature, in schema order.
        intercept: The constant term, or ``0.0`` when none was fitted.
        feature_schema: The schema the model was fitted against.
        target_schema: What it predicts.
        hyperparameters_used: The configuration that produced it.
        training_rows: How many observations it saw.
        iterations: How many solver passes it took; ``0`` for a closed-form fit.
        converged: Whether an iterative fit settled within its tolerance. ``True`` for
            a closed-form fit, which has nothing to converge.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> schema = FeatureSchema(names=("x",))
        >>> target = TargetSchema(name="y", task=TaskKind.REGRESSION)
        >>> fitted = LinearRegression().fit(
        ...     np.array([[0.0], [1.0], [2.0]]),
        ...     np.array([1.0, 3.0, 5.0]),
        ...     feature_schema=schema,
        ...     target_schema=target,
        ... )
        >>> round(fitted.intercept, 6), [round(item, 6) for item in fitted.coefficients]
        (1.0, [2.0])
        >>> fitted.predict(np.array([[3.0]])).round(6).tolist()
        [7.0]
    """

    coefficients: tuple[float, ...]
    intercept: float
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    hyperparameters_used: dict[str, Any]
    training_rows: int = 0
    iterations: int = 0
    converged: bool = True

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.LINEAR

    @property
    def task(self) -> TaskKind:
        """Return the task this model performs."""
        return TaskKind.REGRESSION

    def parameters(self) -> dict[str, Any]:
        """Return the fitted state."""
        return {
            "coefficients": list(self.coefficients),
            "converged": self.converged,
            "hyperparameters": dict(sorted(self.hyperparameters_used.items())),
            "intercept": self.intercept,
            "iterations": self.iterations,
            "training_rows": self.training_rows,
        }

    def predict(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the weighted sum of the features, plus the intercept.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            One prediction per row.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        check_matrix(features, self.feature_schema, family=self.family)
        return features @ np.asarray(self.coefficients, dtype=np.float64) + self.intercept

    def explain(self) -> dict[str, Any]:
        """Return the model-native explanation.

        Returns:
            The coefficient on each named feature, the intercept, and — for a penalised
            fit — which coefficients landed on exactly zero. The zeros are reported as
            a **fact about this fit**, not as a recommendation: this module does not
            act on them, propose a smaller feature set from them, or rank the features
            by magnitude. Coefficient magnitude is not importance unless the features
            share a scale, and this module does not know whether they do.
        """
        by_name = dict(zip(self.feature_schema.names, self.coefficients, strict=True))
        zeroed = sorted(name for name, value in by_name.items() if value == 0.0)
        return {
            "coefficients": by_name,
            "family": self.family.value,
            "intercept": self.intercept,
            "note": (
                "coefficient magnitude is comparable across features only if the "
                "features share a scale; this module neither checks that nor ranks them"
            ),
            "zeroed_features": zeroed,
        }


def _check_alpha(alpha: float) -> None:
    """Refuse an unusable penalty.

    Args:
        alpha: The declared penalty strength.

    Raises:
        ModelSpecError: If it is negative or not finite.
    """
    if not np.isfinite(alpha):
        message = "a penalty strength must be a finite number"
        raise ModelSpecError(message, context={"field": "alpha"})
    if alpha < 0.0:
        message = "a penalty strength cannot be negative"
        raise ModelSpecError(message, context={"field": "alpha", "value": alpha})


def _prepare(
    features: NDArray[np.float64],
    target: NDArray[np.float64],
    *,
    weights: NDArray[np.float64] | None,
    fit_intercept: bool,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return the design matrix and target a solver receives.

    Args:
        features: The training design matrix.
        target: The training target.
        weights: Per-observation sample weights.
        fit_intercept: Whether to prepend a column of ones.

    Returns:
        The design matrix and the target, both weighted where weights were supplied.

    Raises:
        FitError: If there are too few rows or any value is not finite.
    """
    require_rows(features, target)
    finite_or_refuse(features, what="design matrix")
    finite_or_refuse(target, what="target")
    design = add_intercept(features) if fit_intercept else features.astype(np.float64)
    values = target.astype(np.float64)
    if weights is not None:
        finite_or_refuse(weights, what="sample weights")
        root = np.sqrt(weights)[:, None]
        design = design * root
        values = values * root[:, 0]
    return design, values


def _check_rank(rank: int, design: NDArray[np.float64]) -> None:
    """Refuse a least-squares solution that is not determined.

    Args:
        rank: The rank ``lstsq`` reported.
        design: The design matrix.

    Raises:
        FitError: If the matrix is rank-deficient. Refused rather than accepting the
            minimum-norm solution ``lstsq`` would otherwise return: that solution is
            one of infinitely many, it depends on the algorithm, and a caller who did
            not know their features were collinear should find out here rather than
            from coefficients that change when the build does.
    """
    if rank < design.shape[1]:
        message = (
            "the design matrix is rank-deficient, so the least-squares solution is not "
            "determined; two or more features are collinear"
        )
        raise FitError(message, context={"rank": int(rank), "columns": int(design.shape[1])})


def _soft_threshold(value: float, threshold: float) -> float:
    """Return the soft-thresholding operator, the L1 subgradient step.

    Args:
        value: The unpenalised coordinate update.
        threshold: The penalty scaled by the observation count.

    Returns:
        ``value`` shrunk towards zero by ``threshold``, and exactly zero inside it.
    """
    if value > threshold:
        return value - threshold
    if value < -threshold:
        return value + threshold
    return 0.0


def _fitted(
    model: LinearRegression | RidgeRegression | LassoRegression,
    solution: NDArray[np.floating[Any]],
    feature_schema: FeatureSchema,
    target_schema: TargetSchema,
    features: NDArray[np.float64],
    *,
    iterations: int,
    converged: bool = True,
) -> FittedLinear:
    """Assemble a fitted model from a solver's solution vector.

    Args:
        model: The configuration that was fitted.
        solution: The solver's coefficient vector, intercept leading where fitted.
            Typed as any floating precision because ``lstsq`` and ``solve`` return
            whatever numpy resolved for the inputs; every value is read as a Python
            float, so the precision does not reach the stored parameters.
        feature_schema: What the columns are.
        target_schema: What the target is.
        features: The training design matrix, read for its row count.
        iterations: How many solver passes were made.
        converged: Whether an iterative fit settled.

    Returns:
        The fitted model.
    """
    fit_intercept = bool(model.hyperparameters().get("fit_intercept", True))
    intercept = float(solution[0]) if fit_intercept else 0.0
    coefficients = solution[1:] if fit_intercept else solution
    return FittedLinear(
        coefficients=tuple(float(value) for value in coefficients),
        intercept=intercept,
        feature_schema=feature_schema,
        target_schema=target_schema,
        hyperparameters_used=model.hyperparameters(),
        training_rows=int(features.shape[0]),
        iterations=iterations,
        converged=converged,
    )
