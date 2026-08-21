"""What a caller hands the pipeline to fit, and what they hand a fitted model to predict.

Two frozen values. :class:`FitRequest` is a specification plus the partitions it is to
be fitted and measured on; :class:`PredictRequest` is a fitted artefact plus the matrix
to predict for.

**The split between the training partition and the held-out ones is named, not
positional.** A request carries ``train`` and a mapping of held-out partitions by name.
A caller who mislabels them gets a refusal from the leakage check rather than a
silently inverted study — which is what a positional pair would give them, because
nothing about two matrices says which one is the future.

**Held-out partitions reach the fit stage as data the fit cannot see.** They are on the
request because the pipeline needs them for the evaluate stage; they are never passed to
:meth:`~aqrp.ml.protocols.FittableModel.fit`, and
:class:`~aqrp.ml.enums.LeakageKind.TEST_LABELS_READ` is what that structural fact is
called when it is checked.

**A predict request names the artefact, not the model object.** So a prediction can be
made in a different process from the fit, against a model restored from a document,
with the feature schema checked on the way in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.ml.budget import ResourceBudget
from aqrp.ml.errors import ModelSpecError

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from aqrp.ml.artifact import ModelArtifact
    from aqrp.ml.data import SupervisedFrame
    from aqrp.ml.models.registry import ModelRegistry
    from aqrp.ml.spec import ModelSpec

__all__ = ["FitRequest", "PredictRequest"]

#: The partition name the pipeline fits on. A constant rather than a convention, so
#: that "which partition trained this?" has one answer everywhere in the package.
TRAINING_PARTITION = "train"


@dataclass(frozen=True, slots=True, kw_only=True)
class FitRequest:
    """One model, one training partition, and the partitions to measure it on.

    Attributes:
        spec: What to fit.
        train: The training partition. The **only** frame whose target reaches a
            solver.
        held_out: The partitions to measure on, by name — typically ``validation`` and
            ``test``. Their targets are read at the evaluate stage and never at the fit
            stage.
        registry: Where the model factory lives.
        budget: What the fit may consume.
        dataset_id: Which dataset, by its Module 017 identity, for the fit identity.
        dataset_version: Which build of it.
        split_id: The Module 017 split plan's fingerprint, where the caller used one.
        validation_report: The Module 018 report, as a payload, where the caller ran
            one. Recorded on the artefact; **never** consulted to decide anything —
            this module does not judge whether a dataset is fit to use, and Module 018
            already did.
        metadata: Free-form structured detail. Outside every identity.

    Raises:
        ModelSpecError: If the training partition is misnamed, if a held-out partition
            shares its name, or if a frame's schema disagrees with the specification's.

    Example:
        >>> FitRequest.__doc__ is not None
        True
    """

    spec: ModelSpec
    train: SupervisedFrame
    held_out: dict[str, SupervisedFrame] = field(default_factory=dict)
    registry: ModelRegistry | None = None
    budget: ResourceBudget = field(default_factory=ResourceBudget)
    dataset_id: str = ""
    dataset_version: str = ""
    split_id: str = ""
    validation_report: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the request where it is built.

        Raises:
            ModelSpecError: If the partitions are misnamed or the schemas disagree.
        """
        if self.train.partition != TRAINING_PARTITION:
            message = (
                f"the training frame must be named {TRAINING_PARTITION!r}; a mislabelled "
                "partition is how a study gets fitted on its own test set"
            )
            raise ModelSpecError(message, context={"partition": self.train.partition})
        if TRAINING_PARTITION in self.held_out:
            message = "a held-out partition cannot also be called the training partition"
            raise ModelSpecError(message, context={"partition": TRAINING_PARTITION})
        expected = self.spec.feature_schema.schema_id
        for name, frame in (("train", self.train), *self.held_out.items()):
            if frame.feature_schema.schema_id != expected:
                message = (
                    "a partition's feature schema differs from the specification's; "
                    "the same columns in a different order are a different design matrix"
                )
                raise ModelSpecError(
                    message,
                    context={
                        "partition": name,
                        "expected": expected,
                        "received": frame.feature_schema.schema_id,
                    },
                )
            if frame.target_schema.name != self.spec.target_schema.name:
                message = "a partition's target differs from the specification's"
                raise ModelSpecError(
                    message,
                    context={
                        "partition": name,
                        "expected": self.spec.target_schema.name,
                        "received": frame.target_schema.name,
                    },
                )

    @property
    def partitions(self) -> tuple[str, ...]:
        """Return every partition name, training first then held-out in sorted order."""
        return (TRAINING_PARTITION, *sorted(self.held_out))

    def frames(self) -> tuple[SupervisedFrame, ...]:
        """Return every frame, in :attr:`partitions` order.

        Returns:
            The frames. This is what the leakage check is handed, so the overlap and
            ordering checks see every partition of the fit at once.
        """
        return (self.train, *(self.held_out[name] for name in sorted(self.held_out)))

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, without the matrices."""
        return {
            "budget": self.budget.describe(),
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "held_out": {name: frame.describe() for name, frame in sorted(self.held_out.items())},
            "metadata": dict(self.metadata),
            "spec": self.spec.describe(),
            "split_id": self.split_id,
            "train": self.train.describe(),
            "validated": bool(self.validation_report),
        }

    def __str__(self) -> str:
        """Render the request as one operator-readable line."""
        return (
            f"{self.spec.model}: train {self.train.row_count} row(s), "
            f"held out {', '.join(sorted(self.held_out)) or 'nothing'}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PredictRequest:
    """One fitted model and the matrix to predict for.

    Attributes:
        artifact: The fitted model.
        features: The design matrix, with the columns the model was fitted against.
        feature_schema_id: What the caller asserts those columns are. Checked against
            the artefact's recorded schema, so a prediction on the wrong columns is
            refused rather than returned.
        probabilities: Whether to ask for class probabilities as well as labels.
        registry: Where the model factory lives, for restoring the artefact.

    Example:
        >>> PredictRequest.__doc__ is not None
        True
    """

    artifact: ModelArtifact
    features: NDArray[np.float64]
    feature_schema_id: str = ""
    probabilities: bool = False
    registry: ModelRegistry | None = None

    @property
    def row_count(self) -> int:
        """Return how many rows are to be predicted."""
        return int(self.features.shape[0])

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, without the matrix."""
        return {
            "artifact_id": self.artifact.artifact_id,
            "feature_schema_id": self.feature_schema_id,
            "probabilities": self.probabilities,
            "row_count": self.row_count,
        }

    def __str__(self) -> str:
        """Render the request as one operator-readable line."""
        return f"{self.artifact.artifact_id}: {self.row_count} row(s)"
