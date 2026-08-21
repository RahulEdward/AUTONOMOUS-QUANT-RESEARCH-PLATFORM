"""Measuring a model's predictions, and saying so when a number would be meaningless.

Fifteen metrics across three groups — classification, regression and probability — and
one rule that shapes all of them: **a metric that cannot be computed returns a status,
not a number.**

:class:`~aqrp.ml.enums.MetricStatus` has three members and the distinction between the
last two is the point of this module. ``UNDEFINED`` means the metric applies here but
the data would not support it: an empty sample, a constant target for R², one class
present for ROC-AUC, a zero denominator for MAPE. ``NOT_APPLICABLE`` means the metric
has no meaning for this task at all: precision on a regression, R² on a classification.
The remedies differ entirely — one is a data problem, the other a category error — and
a module that returned ``0.0`` for both would put a nonsense number into a report where
it would stay.

**There is no overall score, and there is no comparison.** No weighted composite, no
"model quality", no ranking of two results, no ``best``. Every function here measures
*one* set of predictions against *one* set of observations and returns what it
measured. Putting two of those numbers side by side is a caller's judgement, and
deciding which is better is a research decision that belongs where the trial count is
recorded.

**Nothing here knows what a trade is.** These are properties of a prediction against an
observation: no P&L, no Sharpe ratio, no drawdown, no return. Trading performance is
Module 019's, this layer cannot import it, and a model metric that could see a P&L
would be a model fitted to one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.ml.enums import MetricStatus, TaskKind
from aqrp.ml.errors import EvaluationError
from aqrp.ml.identity import evaluation_identity
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from numpy.typing import NDArray

__all__ = [
    "CLASSIFICATION_METRICS",
    "PROBABILITY_METRICS",
    "REGRESSION_METRICS",
    "ConfusionMatrix",
    "EvaluationResult",
    "MetricValue",
    "evaluate",
]

#: Every classification metric this module computes.
CLASSIFICATION_METRICS: Final[tuple[str, ...]] = (
    "accuracy",
    "precision",
    "recall",
    "f1",
    "balanced_accuracy",
)

#: Every regression metric this module computes.
REGRESSION_METRICS: Final[tuple[str, ...]] = ("mae", "mse", "rmse", "r2", "mape")

#: Every metric this module computes from predicted probabilities.
PROBABILITY_METRICS: Final[tuple[str, ...]] = ("log_loss", "roc_auc", "brier_score")

#: The standing note carried on every evaluation result, so a consumer who reads only
#: the JSON knows what the document does not claim.
EVALUATION_NOTE: Final[str] = (
    "these are properties of predictions against observations; nothing here is a "
    "trading result, an overall score, or a comparison with another model"
)

#: Probabilities are clipped into this range before a logarithm is taken. A predicted
#: probability of exactly zero on an observed positive gives an infinite log loss,
#: which is arithmetically correct and useless in a report.
LOG_EPSILON = 1e-15


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricValue:
    """One measurement, or the reason there is not one.

    Attributes:
        name: The metric's name.
        status: Whether a number is present, and why not when it is not.
        value: The measurement, when the status is ``DEFINED``.
        reason: Why there is no number, when there is not.
        detail: Structured context — the sample size, the classes present.

    Raises:
        EvaluationError: If a ``DEFINED`` value is absent or not finite, or if a
            non-``DEFINED`` value carries no reason.

    Example:
        >>> MetricValue.defined("mae", 0.25).value
        0.25
        >>> MetricValue.undefined("r2", "the target is constant").status.value
        'undefined'
    """

    name: str
    status: MetricStatus
    value: float | None = None
    reason: str = ""
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the measurement where it is built.

        Raises:
            EvaluationError: If the status and the value contradict each other.
        """
        if self.status is MetricStatus.DEFINED:
            if self.value is None or not math.isfinite(self.value):
                message = "a defined metric carries a finite value"
                raise EvaluationError(message, context={"metric": self.name, "value": self.value})
        elif not self.reason.strip():
            message = "a metric without a value must say why"
            raise EvaluationError(
                message, context={"metric": self.name, "status": self.status.value}
            )

    @classmethod
    def defined(cls, name: str, value: float, **detail: Any) -> MetricValue:
        """Return a computed measurement.

        Args:
            name: The metric's name.
            value: The measurement.
            **detail: Structured context.

        Returns:
            The value.

        Raises:
            EvaluationError: If the value is not finite.
        """
        return cls(name=name, status=MetricStatus.DEFINED, value=value, detail=detail)

    @classmethod
    def undefined(cls, name: str, reason: str, **detail: Any) -> MetricValue:
        """Return a metric that applies here but could not be computed.

        Args:
            name: The metric's name.
            reason: Why not.
            **detail: Structured context.

        Returns:
            The value.
        """
        return cls(name=name, status=MetricStatus.UNDEFINED, reason=reason, detail=detail)

    @classmethod
    def not_applicable(cls, name: str, reason: str, **detail: Any) -> MetricValue:
        """Return a metric that has no meaning for this task.

        Args:
            name: The metric's name.
            reason: Why it does not apply.
            **detail: Structured context.

        Returns:
            The value.
        """
        return cls(name=name, status=MetricStatus.NOT_APPLICABLE, reason=reason, detail=detail)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "detail": dict(self.detail),
            "name": self.name,
            "reason": self.reason,
            "status": self.status.value,
            "value": None if self.value is None else round(self.value, 12),
        }

    def __str__(self) -> str:
        """Render the measurement as one operator-readable line."""
        if self.status is MetricStatus.DEFINED and self.value is not None:
            return f"{self.name:<20} {self.value:>14.6f}"
        return f"{self.name:<20} {self.status.value:>14}  ({self.reason})"


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfusionMatrix:
    """Observed classes against predicted ones.

    Attributes:
        classes: The class labels, ascending. Rows and columns are in this order.
        counts: ``counts[i][j]`` is the number of observations of class ``i`` predicted
            as class ``j``.

    Example:
        >>> matrix = ConfusionMatrix(classes=(0.0, 1.0), counts=((2, 1), (0, 3)))
        >>> matrix.total, matrix.correct
        (6, 5)
    """

    classes: tuple[float, ...]
    counts: tuple[tuple[int, ...], ...]

    @property
    def total(self) -> int:
        """Return how many observations the matrix covers."""
        return sum(sum(row) for row in self.counts)

    @property
    def correct(self) -> int:
        """Return how many observations were predicted as their own class."""
        return sum(self.counts[index][index] for index in range(len(self.classes)))

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "classes": list(self.classes),
            "correct": self.correct,
            "counts": [list(row) for row in self.counts],
            "total": self.total,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one observed class per line."""
        header = "observed \\ predicted  " + "  ".join(f"{label:>10g}" for label in self.classes)
        rows = [
            f"{label:>20g}  " + "  ".join(f"{count:>10d}" for count in row)
            for label, row in zip(self.classes, self.counts, strict=True)
        ]
        return (header, *rows)


@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationResult:
    """Everything measured about one set of predictions.

    Attributes:
        task: What kind of prediction was measured.
        partition: Which partition it was measured on.
        values: The measurements, by metric name.
        confusion: The confusion matrix, for a classification.
        observations: How many rows were measured.
        artifact_id: The model measured, where the caller supplied it.

    Example:
        >>> import numpy as np
        >>> result = evaluate(
        ...     np.array([1.0, 2.0, 3.0]),
        ...     np.array([1.1, 1.9, 3.2]),
        ...     task=TaskKind.REGRESSION,
        ...     partition="test",
        ... )
        >>> result.value("mae") is not None
        True
        >>> result.status("precision").value
        'not_applicable'
    """

    task: TaskKind
    partition: str = ""
    values: Mapping[str, MetricValue] = field(default_factory=dict)
    confusion: ConfusionMatrix | None = None
    observations: int = 0
    artifact_id: str = ""

    @property
    def evaluation_id(self) -> str:
        """Return the measurement's identity.

        Returns:
            The ``ev-`` identifier, over the model, the partition and the metric names.
        """
        return evaluation_identity(
            artifact_id=self.artifact_id,
            partition=self.partition,
            metrics=tuple(self.values),
        )

    @property
    def defined(self) -> tuple[str, ...]:
        """Return the metrics that produced a number, sorted."""
        return tuple(sorted(name for name, item in self.values.items() if item.status.has_value))

    def value(self, name: str) -> float | None:
        """Return one measurement, or ``None`` when there is not one.

        Args:
            name: The metric's name.

        Returns:
            The number, or ``None`` for an undefined or inapplicable metric — and for
            one that was never computed. The caller who needs to tell those apart calls
            :meth:`status`.
        """
        item = self.values.get(name)
        return item.value if item is not None else None

    def status(self, name: str) -> MetricStatus:
        """Return why a metric has no number, or that it has one.

        Args:
            name: The metric's name.

        Returns:
            The status. ``NOT_APPLICABLE`` for a metric this result never computed,
            because a metric absent from a classification result is absent precisely
            because it does not apply.
        """
        item = self.values.get(name)
        return item.status if item is not None else MetricStatus.NOT_APPLICABLE

    def require(self, name: str) -> float:
        """Return one measurement, refusing if there is not one.

        For a caller who would rather stop than branch. The default path returns a
        status, because an evaluation that halts at the first undefined metric cannot
        say how much of the report is real.

        Args:
            name: The metric's name.

        Returns:
            The number.

        Raises:
            EvaluationError: If the metric produced no number.
        """
        item = self.values.get(name)
        if item is None or item.value is None:
            message = "that metric produced no value"
            raise EvaluationError(
                message,
                context={
                    "metric": name,
                    "status": self.status(name).value,
                    "reason": item.reason if item else "the metric was not computed",
                },
            )
        return item.value

    def fingerprint(self) -> str:
        """Return the digest of the whole measurement."""
        return hash_value(
            {
                "confusion": self.confusion.describe() if self.confusion else None,
                "kind": "ml-evaluation",
                "observations": self.observations,
                "partition": self.partition,
                "task": self.task.value,
                "values": {name: item.describe() for name, item in sorted(self.values.items())},
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "artifact_id": self.artifact_id,
            "confusion": self.confusion.describe() if self.confusion else None,
            "defined": list(self.defined),
            "evaluation_id": self.evaluation_id,
            "fingerprint": self.fingerprint(),
            "note": EVALUATION_NOTE,
            "observations": self.observations,
            "partition": self.partition,
            "task": self.task.value,
            "values": {name: item.describe() for name, item in sorted(self.values.items())},
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one metric per line."""
        rendered = [
            f"partition    {self.partition or '-'}",
            f"observations {self.observations}",
        ]
        rendered.extend(str(item) for _, item in sorted(self.values.items()))
        if self.confusion is not None:
            rendered.extend(self.confusion.lines())
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the result as its partition and defined-metric count."""
        return (
            f"{self.partition or 'unnamed'}: {len(self.defined)}/{len(self.values)} "
            "metric(s) defined"
        )


def evaluate(
    observed: NDArray[np.float64],
    predicted: NDArray[np.float64],
    *,
    task: TaskKind,
    partition: str = "",
    probabilities: NDArray[np.float64] | None = None,
    classes: Sequence[float] = (),
    artifact_id: str = "",
) -> EvaluationResult:
    """Measure one set of predictions against one set of observations.

    Args:
        observed: The true values.
        predicted: The model's predictions, one per observation.
        task: What kind of prediction it is. Decides which metrics apply; the rest are
            returned ``NOT_APPLICABLE`` rather than omitted, so a reader can tell a
            metric that does not apply from one nobody asked for.
        partition: Which partition this is, for the record.
        probabilities: Predicted class probabilities, shape ``(rows, classes)``, where
            the model produces them. Without them the probability metrics are
            ``UNDEFINED`` rather than absent.
        classes: The class labels, ascending, for a classification.
        artifact_id: The model measured, for the identity.

    Returns:
        The result. Every metric in the three catalogues appears, each either measured
        or carrying the reason it is not.

    Raises:
        EvaluationError: If the two arrays disagree on their length.

    Example:
        >>> import numpy as np
        >>> result = evaluate(
        ...     np.array([0.0, 1.0, 1.0, 0.0]),
        ...     np.array([0.0, 1.0, 0.0, 0.0]),
        ...     task=TaskKind.BINARY_CLASSIFICATION,
        ...     classes=[0.0, 1.0],
        ... )
        >>> result.value("accuracy")
        0.75
        >>> result.status("r2").value
        'not_applicable'
    """
    if observed.shape[0] != predicted.shape[0]:
        message = "the observed and predicted arrays disagree on their length"
        raise EvaluationError(
            message,
            context={
                "observed": int(observed.shape[0]),
                "predicted": int(predicted.shape[0]),
            },
        )
    values: dict[str, MetricValue] = {}
    confusion: ConfusionMatrix | None = None

    if task.is_regression:
        values.update(_regression_metrics(observed, predicted))
        for name in (*CLASSIFICATION_METRICS, *PROBABILITY_METRICS):
            values[name] = MetricValue.not_applicable(
                name, "the task is a regression, so this classification metric has no meaning"
            )
    else:
        labels = tuple(classes) or tuple(
            float(item) for item in np.unique(np.concatenate([observed, predicted]))
        )
        confusion = _confusion(observed, predicted, labels)
        values.update(_classification_metrics(observed, predicted, labels, confusion))
        values.update(_probability_metrics(observed, probabilities, labels))
        for name in REGRESSION_METRICS:
            values[name] = MetricValue.not_applicable(
                name, "the task is a classification, so this regression metric has no meaning"
            )

    return EvaluationResult(
        task=task,
        partition=partition,
        values=values,
        confusion=confusion,
        observations=int(observed.shape[0]),
        artifact_id=artifact_id,
    )


def _regression_metrics(
    observed: NDArray[np.float64], predicted: NDArray[np.float64]
) -> dict[str, MetricValue]:
    """Measure a regression.

    Args:
        observed: The true values.
        predicted: The predictions.

    Returns:
        Every regression metric, measured or explained.
    """
    if observed.size == 0:
        return {
            name: MetricValue.undefined(name, "the partition holds no observations")
            for name in REGRESSION_METRICS
        }
    error = observed - predicted
    mse = float(np.mean(error**2))
    values = {
        "mae": MetricValue.defined("mae", float(np.mean(np.abs(error)))),
        "mse": MetricValue.defined("mse", mse),
        "rmse": MetricValue.defined("rmse", float(np.sqrt(mse))),
    }

    variance = float(np.var(observed))
    values["r2"] = (
        MetricValue.defined("r2", 1.0 - mse / variance)
        if variance > 0.0
        else MetricValue.undefined(
            "r2",
            "the observed target is constant, so there is no variance to explain",
            variance=variance,
        )
    )

    nonzero = observed != 0.0
    values["mape"] = (
        MetricValue.defined(
            "mape",
            float(np.mean(np.abs(error[nonzero] / observed[nonzero]))) * 100.0,
            excluded_zero_rows=int(np.sum(~nonzero)),
        )
        if bool(np.any(nonzero))
        else MetricValue.undefined(
            "mape",
            "every observed value is zero, so a percentage error has no denominator",
        )
    )
    return values


def _classification_metrics(
    observed: NDArray[np.float64],
    predicted: NDArray[np.float64],
    classes: tuple[float, ...],
    confusion: ConfusionMatrix,
) -> dict[str, MetricValue]:
    """Measure a classification.

    Args:
        observed: The true labels.
        predicted: The predicted labels.
        classes: The class labels, ascending.
        confusion: The confusion matrix.

    Returns:
        Every classification metric, measured or explained.

    Note:
        Precision, recall and F1 are **macro-averaged** — the unweighted mean over
        classes — and the choice is stated on every value's detail. Macro treats a rare
        class as equal to a common one, which is usually what a financial classification
        wants and is emphatically not what micro-averaging gives; a module that averaged
        one way without saying so would report a number most readers would misinterpret.
    """
    if observed.size == 0:
        return {
            name: MetricValue.undefined(name, "the partition holds no observations")
            for name in CLASSIFICATION_METRICS
        }
    correct = float(np.sum(observed == predicted))
    values = {"accuracy": MetricValue.defined("accuracy", correct / observed.size)}

    precisions: list[float] = []
    recalls: list[float] = []
    for label in classes:
        predicted_positive = float(np.sum(predicted == label))
        actual_positive = float(np.sum(observed == label))
        true_positive = float(np.sum((predicted == label) & (observed == label)))
        precisions.append(
            true_positive / predicted_positive if predicted_positive > 0.0 else math.nan
        )
        recalls.append(true_positive / actual_positive if actual_positive > 0.0 else math.nan)

    precision = _nanmean(precisions)
    recall = _nanmean(recalls)
    values["precision"] = (
        MetricValue.defined("precision", precision, averaging="macro", classes=list(classes))
        if precision is not None
        else MetricValue.undefined(
            "precision", "no class was ever predicted, so there is no precision to average"
        )
    )
    values["recall"] = (
        MetricValue.defined("recall", recall, averaging="macro", classes=list(classes))
        if recall is not None
        else MetricValue.undefined(
            "recall", "no class is present in the observations, so there is no recall"
        )
    )
    values["balanced_accuracy"] = (
        MetricValue.defined("balanced_accuracy", recall, averaging="macro")
        if recall is not None
        else MetricValue.undefined("balanced_accuracy", "no class is present in the observations")
    )

    if precision is None or recall is None:
        values["f1"] = MetricValue.undefined(
            "f1", "precision or recall is undefined, so their harmonic mean is too"
        )
    elif precision + recall <= 0.0:
        values["f1"] = MetricValue.undefined(
            "f1", "precision and recall are both zero, so the harmonic mean is undefined"
        )
    else:
        values["f1"] = MetricValue.defined(
            "f1", 2.0 * precision * recall / (precision + recall), averaging="macro"
        )

    del confusion
    return values


def _probability_metrics(
    observed: NDArray[np.float64],
    probabilities: NDArray[np.float64] | None,
    classes: tuple[float, ...],
) -> dict[str, MetricValue]:
    """Measure predicted probabilities.

    Args:
        observed: The true labels.
        probabilities: The predicted probabilities, or ``None``.
        classes: The class labels, ascending.

    Returns:
        Every probability metric, measured or explained.
    """
    if probabilities is None:
        return {
            name: MetricValue.undefined(name, "the model produced no class probabilities")
            for name in PROBABILITY_METRICS
        }
    if observed.size == 0:
        return {
            name: MetricValue.undefined(name, "the partition holds no observations")
            for name in PROBABILITY_METRICS
        }

    index = {label: position for position, label in enumerate(classes)}
    rows = np.arange(observed.size)
    columns = np.array([index.get(float(label), 0) for label in observed])
    truth = np.clip(probabilities[rows, columns], LOG_EPSILON, 1.0)
    values = {
        "log_loss": MetricValue.defined(
            "log_loss", float(-np.mean(np.log(truth))), clipped_at=LOG_EPSILON
        )
    }

    binary_classes = 2
    if len(classes) == binary_classes and probabilities.shape[1] == binary_classes:
        positive = probabilities[:, 1]
        outcome = (observed == classes[1]).astype(np.float64)
        values["brier_score"] = MetricValue.defined(
            "brier_score", float(np.mean((positive - outcome) ** 2))
        )
        values["roc_auc"] = _roc_auc(outcome, positive)
    else:
        for name in ("brier_score", "roc_auc"):
            values[name] = MetricValue.undefined(
                name,
                "this build computes it for two classes only",
                classes=len(classes),
            )
    return values


def _roc_auc(outcome: NDArray[np.float64], scores: NDArray[np.float64]) -> MetricValue:
    """Return the area under the ROC curve, by the rank-sum identity.

    Args:
        outcome: The binary outcome, 1 for the positive class.
        scores: The predicted probability of the positive class.

    Returns:
        The measurement, or ``UNDEFINED`` when only one class is present — in which
        case there is no pair of one positive and one negative to rank, and the area is
        not a number rather than being 0.5.

    Note:
        Computed as the normalised Mann-Whitney statistic, with **average ranks for
        ties**. Ties matter here: a model that predicts the same probability for every
        row has an AUC of exactly 0.5 under average ranking, and something arbitrary
        under any tie-break that picks a side.
    """
    positives = float(np.sum(outcome == 1.0))
    negatives = float(np.sum(outcome == 0.0))
    if positives == 0.0 or negatives == 0.0:
        return MetricValue.undefined(
            "roc_auc",
            "only one class is present, so there is no positive/negative pair to rank",
            positives=int(positives),
            negatives=int(negatives),
        )
    order = np.argsort(scores, kind="stable")
    ranks = np.empty(scores.size, dtype=np.float64)
    ranks[order] = np.arange(1, scores.size + 1, dtype=np.float64)
    unique, inverse, counts = np.unique(scores, return_inverse=True, return_counts=True)
    for position in range(unique.size):
        if counts[position] > 1:
            tied = inverse == position
            ranks[tied] = float(np.mean(ranks[tied]))
    rank_sum = float(np.sum(ranks[outcome == 1.0]))
    area = (rank_sum - positives * (positives + 1.0) / 2.0) / (positives * negatives)
    return MetricValue.defined("roc_auc", area, ties="average rank")


def _confusion(
    observed: NDArray[np.float64],
    predicted: NDArray[np.float64],
    classes: tuple[float, ...],
) -> ConfusionMatrix:
    """Return the confusion matrix.

    Args:
        observed: The true labels.
        predicted: The predicted labels.
        classes: The class labels, ascending.

    Returns:
        The matrix, rows observed and columns predicted.
    """
    counts = tuple(
        tuple(int(np.sum((observed == actual) & (predicted == guess))) for guess in classes)
        for actual in classes
    )
    return ConfusionMatrix(classes=classes, counts=counts)


def _nanmean(values: Sequence[float]) -> float | None:
    """Return the mean of the values that are numbers.

    Args:
        values: The per-class measurements, with ``nan`` where a class had no support.

    Returns:
        The mean over the defined entries, or ``None`` when none is defined. Classes
        with no support are **excluded** rather than counted as zero: counting them as
        zero would drag a macro average down for a class the model was never given a
        chance to predict.
    """
    defined = [item for item in values if not math.isnan(item)]
    return sum(defined) / len(defined) if defined else None
