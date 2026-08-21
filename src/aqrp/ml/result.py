"""What a fit produced, and what a prediction produced.

Two frozen values. :class:`FitResult` is the complete account of one run through the
pipeline — the artefact, the leakage report, the per-partition evaluations, what was
consumed, what was warned about, and what broke. :class:`PredictionResult` is one set
of predictions with the model that made them named.

**A fit result never says whether the model is any good.** It carries measurements,
each with a status; it has no ``score``, no ``quality``, no ``passed`` and no
``best_metric``. Whether an R² of 0.02 is worth having is a research judgement that
depends on the question being asked, and this module does not know the question.

**A failed fit is a result, not an exception.** The pipeline catches what the solver
raised, records the state as ``FAILED`` or ``REFUSED`` with the reason, and returns a
result carrying everything that did happen — the leakage report, the frames' preparation
accounts, the resources consumed up to the failure. A caller fitting forty models over a
walk-forward wants the thirty-nine that worked, not an exception on the eighth.

**Evaluations are keyed by partition and never merged.** A metric measured on the
validation partition and the same metric measured on the test partition are different
numbers about different periods. There is no combined figure, because combining them
would need a weighting nobody declared.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.ml.budget import ResourceUsage
from aqrp.ml.enums import DeterminismLevel, FitState
from aqrp.ml.errors import ModelSpecError
from aqrp.ml.leakage import LeakageReport
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.ml.artifact import ModelArtifact
    from aqrp.ml.data import FramePreparation
    from aqrp.ml.evaluation import EvaluationResult

__all__ = ["FitResult", "PredictionResult"]

#: The standing note carried on every fit result, so a consumer who reads only the JSON
#: knows what the document does not claim.
FIT_NOTE = (
    "this result reports what was fitted and what was measured; it contains no "
    "judgement about whether the model is good, no comparison with another model, and "
    "no trading outcome"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FitResult:
    """The complete account of one run through the pipeline.

    Attributes:
        state: Where the fit ended.
        fit_id: What was fitted — computable before the solver ran, so present even on
            a failure.
        artifact: The fitted model, when there is one.
        leakage: What the structural checks found. Present on every result, including a
            refused one, because the refusal is frequently *because* of what it holds.
        evaluations: The measurements, by partition name.
        preparation: What building each partition's frame cost, by partition name.
        usage: What the fit consumed.
        determinism: How reproducible the fit was.
        warnings: Non-fatal observations.
        errors: What broke, when something did.
        reason: Why the fit is in the state it is in. Required for every state but
            ``FITTED``.
        started_at: When it started, as an ISO-8601 instant. Metadata: never
            fingerprinted.
        finished_at: When it ended. Metadata.

    Raises:
        ModelSpecError: If a state that requires a reason carries none, or a ``FITTED``
            result carries no artefact.

    Example:
        >>> result = FitResult(
        ...     state=FitState.REFUSED, fit_id="ft-1", reason="the target is a feature"
        ... )
        >>> result.succeeded
        False
        >>> result.describe()["state"]
        'refused'
    """

    state: FitState
    fit_id: str
    artifact: ModelArtifact | None = None
    leakage: LeakageReport = field(default_factory=LeakageReport)
    evaluations: Mapping[str, EvaluationResult] = field(default_factory=dict)
    preparation: Mapping[str, FramePreparation] = field(default_factory=dict)
    usage: ResourceUsage = field(default_factory=ResourceUsage)
    determinism: DeterminismLevel = DeterminismLevel.DETERMINISTIC
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    reason: str = ""
    started_at: str = ""
    finished_at: str = ""

    def __post_init__(self) -> None:
        """Validate the account where it is built.

        Raises:
            ModelSpecError: If a refused or failed fit carries no reason, or a fitted
                one carries no artefact.
        """
        if self.state.requires_reason and not self.reason.strip():
            message = "a fit that did not succeed must record why"
            raise ModelSpecError(
                message, context={"state": self.state.value, "fit_id": self.fit_id}
            )
        if self.state is FitState.FITTED and self.artifact is None:
            message = "a fitted result carries the artefact it produced"
            raise ModelSpecError(message, context={"fit_id": self.fit_id})

    @property
    def succeeded(self) -> bool:
        """Return whether the fit produced a model.

        Returns:
            ``True`` only for ``FITTED``. Not a judgement about the model — a fit that
            succeeded may have produced something useless, and this says nothing about
            that.
        """
        return self.state is FitState.FITTED

    @property
    def artifact_id(self) -> str:
        """Return the fitted model's identity, or the empty string when there is none."""
        return self.artifact.artifact_id if self.artifact is not None else ""

    def evaluation(self, partition: str) -> EvaluationResult | None:
        """Return the measurement on one partition.

        Args:
            partition: Which partition.

        Returns:
            The result, or ``None`` when that partition was not measured.
        """
        return self.evaluations.get(partition)

    def metric(self, partition: str, name: str) -> float | None:
        """Return one measurement on one partition.

        Args:
            partition: Which partition.
            name: Which metric.

        Returns:
            The number, or ``None`` when the partition was not measured or the metric
            produced no value. A caller who needs to tell those apart reads the
            evaluation's status.
        """
        evaluation = self.evaluations.get(partition)
        return evaluation.value(name) if evaluation is not None else None

    def fingerprint(self) -> str:
        """Return the digest of the outcome.

        Returns:
            The digest over the state, the fit identity, the artefact, the leakage
            report, every evaluation and the work consumed. **The timestamps and the
            wall-clock duration are excluded**, so the same fit on two machines on two
            days produces the same value — which is what makes "was this reproduced?"
            answerable by comparing two strings.
        """
        return hash_value(
            {
                "artifact": self.artifact_id,
                "determinism": self.determinism.value,
                "errors": list(self.errors),
                "evaluations": {
                    name: item.fingerprint() for name, item in sorted(self.evaluations.items())
                },
                "fit_id": self.fit_id,
                "kind": "ml-fit-result",
                "leakage": self.leakage.fingerprint(),
                "reason": self.reason,
                "state": self.state.value,
                "usage": self.usage.fingerprint(),
                "warnings": list(self.warnings),
            }
        )

    def describe(self, *, parameters: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Args:
            parameters: Whether to include the fitted state in the artefact.

        Returns:
            The whole account, with the timing in its own block so a reader comparing
            two results can see at a glance which fields are metadata.
        """
        return {
            "artifact": (self.artifact.describe(parameters=parameters) if self.artifact else None),
            "determinism": self.determinism.value,
            "errors": list(self.errors),
            "evaluations": {
                name: item.describe() for name, item in sorted(self.evaluations.items())
            },
            "fingerprint": self.fingerprint(),
            "fit_id": self.fit_id,
            "leakage": self.leakage.describe(),
            "note": FIT_NOTE,
            "preparation": {
                name: item.describe() for name, item in sorted(self.preparation.items())
            },
            "reason": self.reason,
            "state": self.state.value,
            "timing": {"finished_at": self.finished_at, "started_at": self.started_at},
            "usage": self.usage.describe(),
            "warnings": list(self.warnings),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the result as JSON.

        Args:
            indent: Indentation, or ``None`` for the compact form.

        Returns:
            The document.
        """
        import json  # noqa: PLC0415 - keeps the import off the hot path

        return json.dumps(
            self.describe(parameters=True), indent=indent, sort_keys=True, ensure_ascii=False
        )

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        rendered = [
            f"state      {self.state.value}",
            f"fit        {self.fit_id}",
            f"artifact   {self.artifact_id or '-'}",
            f"leakage    {self.leakage}",
            str(self.usage),
        ]
        if self.reason:
            rendered.append(f"reason     {self.reason}")
        for name, evaluation in sorted(self.evaluations.items()):
            rendered.append(f"-- {name}")
            rendered.extend(f"   {line}" for line in evaluation.lines())
        rendered.extend(f"warning    {item}" for item in self.warnings)
        rendered.extend(f"error      {item}" for item in self.errors)
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the result as its state and identity."""
        return f"{self.fit_id} [{self.state.value}]"


@dataclass(frozen=True, slots=True, kw_only=True)
class PredictionResult:
    """One set of predictions, with the model that made them named.

    Attributes:
        artifact_id: The model that predicted.
        predictions: One value per row — a quantity for a regression, a class label for
            a classification.
        probabilities: One row of class probabilities per observation, where the model
            produces them.
        classes: The class labels the probability columns correspond to, ascending.
        feature_schema_id: The columns predicted on, checked against the artefact's.
        row_count: How many rows were predicted.

    Example:
        >>> import numpy as np
        >>> result = PredictionResult(
        ...     artifact_id="ma-1", predictions=np.array([1.0, 2.0]), row_count=2
        ... )
        >>> result.has_probabilities
        False
        >>> result.describe()["row_count"]
        2
    """

    artifact_id: str
    predictions: NDArray[np.float64]
    probabilities: NDArray[np.float64] | None = None
    classes: tuple[float, ...] = ()
    feature_schema_id: str = ""
    row_count: int = 0

    @property
    def has_probabilities(self) -> bool:
        """Return whether class probabilities accompany the labels."""
        return self.probabilities is not None

    def fingerprint(self) -> str:
        """Return the digest of the predictions.

        Returns:
            The digest over the model identity, the schema and the values, rounded to
            twelve decimal places — so a prediction reproduced through a different but
            mathematically equivalent path fingerprints identically rather than
            differing in the last bit.
        """
        import numpy as np  # noqa: PLC0415 - kept local so the module imports cheaply

        return hash_value(
            {
                "artifact": self.artifact_id,
                "feature_schema": self.feature_schema_id,
                "kind": "ml-prediction",
                "predictions": np.round(self.predictions, 12).tolist(),
                "probabilities": (
                    None
                    if self.probabilities is None
                    else np.round(self.probabilities, 12).tolist()
                ),
            }
        )

    def describe(self, *, values: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Args:
            values: Whether to include the predictions themselves. Excluded by default:
                a prediction set is frequently a million numbers, and the fingerprint is
                what a reader is checking.

        Returns:
            The view.
        """
        described: dict[str, Any] = {
            "artifact_id": self.artifact_id,
            "classes": list(self.classes),
            "feature_schema_id": self.feature_schema_id,
            "fingerprint": self.fingerprint(),
            "has_probabilities": self.has_probabilities,
            "row_count": self.row_count,
        }
        if values:
            described["predictions"] = self.predictions.tolist()
            if self.probabilities is not None:
                described["probabilities"] = self.probabilities.tolist()
        return described

    def __len__(self) -> int:
        """Return how many rows were predicted."""
        return self.row_count

    def __str__(self) -> str:
        """Render the result as one operator-readable line."""
        return f"{self.artifact_id}: {self.row_count} prediction(s)"
