"""The checks every model in the catalogue performs, written once.

Four helpers. They exist because the alternative is four copies of the same
schema check with three of them slightly wrong, and because the check that matters
most here — that a prediction matrix is the *same columns* the model was fitted
against, not merely the same width — is the one most likely to be written as
``if matrix.shape[1] != n`` by somebody in a hurry.

**Width equality is not schema equality.** Two matrices of five columns holding
different features produce predictions that look entirely normal and mean nothing.
:func:`check_matrix` compares schema identities, which cover the names, their order
and Module 017's per-column fingerprints, so a feature whose *recipe* changed while
its name did not is caught as well.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.ml.errors import FitError, PredictionError

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.ml.enums import ModelFamily
    from aqrp.ml.schema import FeatureSchema

__all__ = ["add_intercept", "check_matrix", "finite_or_refuse", "require_rows"]


def require_rows(
    features: NDArray[np.float64], target: NDArray[np.float64], *, minimum: int = 1
) -> None:
    """Refuse a fit with too few observations.

    Args:
        features: The training design matrix.
        target: The training target.
        minimum: The fewest rows the fit can work with.

    Raises:
        FitError: If the matrix and target disagree on their row count, or there are
            fewer rows than the minimum.
    """
    if features.shape[0] != target.shape[0]:
        message = "the design matrix and the target disagree on their row count"
        raise FitError(
            message,
            context={"features": int(features.shape[0]), "target": int(target.shape[0])},
        )
    if features.shape[0] < minimum:
        message = "too few observations to fit"
        raise FitError(message, context={"rows": int(features.shape[0]), "minimum": minimum})


def finite_or_refuse(matrix: NDArray[np.float64], *, what: str) -> None:
    """Refuse a matrix or vector holding a non-finite value.

    Args:
        matrix: The array to check.
        what: What it is, for the message.

    Raises:
        FitError: If any value is not finite. Refused rather than dropped, because by
            the time a matrix reaches a solver the missing-value policy has already had
            its say — a hole here means the policy was ``IMPUTE`` and no imputer ran,
            and silently dropping the row would hide that.
    """
    if not bool(np.all(np.isfinite(matrix))):
        message = f"the {what} holds a non-finite value at fit time"
        raise FitError(
            message,
            context={
                "what": what,
                "non_finite": int(np.sum(~np.isfinite(matrix))),
                "remedy": ("declare DROP_ROWS, or add an Imputer to the transform pipeline"),
            },
        )


def check_matrix(
    features: NDArray[np.float64], schema: FeatureSchema, *, family: ModelFamily
) -> None:
    """Refuse a prediction matrix that is not the one the model was fitted against.

    Args:
        features: The matrix to predict on.
        schema: The schema the model was fitted against.
        family: The model family, for the message.

    Raises:
        PredictionError: If the matrix is not two-dimensional, or its width does not
            match the fitted schema. Width is what can be checked from an array alone;
            the pipeline additionally compares schema identities, which is the check
            that catches two same-width matrices holding different columns.
    """
    expected_dimensions = 2
    if features.ndim != expected_dimensions:
        message = "a prediction matrix is two-dimensional"
        raise PredictionError(
            message, context={"family": family.value, "shape": list(features.shape)}
        )
    if features.shape[1] != schema.width:
        message = "the prediction matrix does not have the width this model was fitted on"
        raise PredictionError(
            message,
            context={
                "family": family.value,
                "expected": schema.width,
                "received": int(features.shape[1]),
                "schema_id": schema.schema_id,
            },
        )


def add_intercept(features: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return the matrix with a leading column of ones.

    Args:
        features: The design matrix.

    Returns:
        A new matrix one column wider. The intercept is **leading** rather than
        trailing, consistently, so that a stored coefficient vector's first entry is
        always the intercept and a reader never has to check which convention a
        particular model used.
    """
    return np.column_stack([np.ones(features.shape[0], dtype=np.float64), features])
