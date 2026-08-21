"""The design matrix, the target vector, and everything that was done to build them.

One frozen value, :class:`SupervisedFrame`: an ordered feature matrix, a target
vector, the row indices they came from, the timestamps of those rows, and optional
sample weights. Plus :class:`FramePreparation`, the account of what building it cost
in observations.

**Nothing here happens silently.** The four things a modelling layer is most tempted
to do quietly are all refused or recorded:

*Never silently shuffle.* Rows keep the order the dataset gave them, which for a
financial dataset is time order. There is no shuffle argument. A caller who wants one
does it themselves, outside, where it is visible.

*Never silently resample.* No upsampling of a minority class, no downsampling of a
majority one. Class imbalance is a fact about the data; a frame that quietly changed
it would make every metric downstream a measurement of the resampling.

*Never silently impute.* A missing value is either refused, or the row is dropped and
counted, or an explicit :class:`~aqrp.ml.transforms.Imputer` fills it — and in the
third case the imputer is fitted on the training partition alone, like every other
transform.

*Never silently drop rows.* Dropping is a declared policy, and
:class:`FramePreparation` records exactly how many rows went and why. A fit whose
training set lost a third of its rows to holes is a different study from one that did
not, and the count is the only thing that says so.

**The frame carries row indices, not just values.** Every row knows which dataset row
it came from, which is what lets :mod:`aqrp.ml.leakage` check two partitions for
overlap by identity rather than by hoping the slices were disjoint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import MissingValuePolicy
from aqrp.ml.errors import ModelSpecError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.datasets.dataset import Dataset
    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = ["FramePreparation", "SupervisedFrame", "build_frame"]


@dataclass(frozen=True, slots=True, kw_only=True)
class FramePreparation:
    """What building a frame cost, in observations.

    Attributes:
        requested_rows: How many rows the partition held before anything was removed.
        retained_rows: How many survived.
        dropped_missing_feature: Rows dropped that held a missing feature value.
        dropped_missing_target: Rows dropped that held a missing target value.
        dropped_missing_weight: Rows dropped that held a missing sample weight.
            These three count *causes*, not disjoint sets: a row with both a feature
            hole and a target hole is counted in each, so they can sum to more than
            :attr:`dropped_rows`. Reported by cause because "which kind of hole cost
            me a third of my training set" is the question a caller actually has.
        policy: The missing-value policy in force.
        warnings: Anything a reader should know that did not stop the build.

    Example:
        >>> preparation = FramePreparation(
        ...     requested_rows=100,
        ...     retained_rows=95,
        ...     dropped_missing_feature=5,
        ...     policy=MissingValuePolicy.DROP_ROWS,
        ... )
        >>> preparation.dropped_rows
        5
        >>> preparation.retention
        0.95
    """

    requested_rows: int
    retained_rows: int
    dropped_missing_feature: int = 0
    dropped_missing_target: int = 0
    dropped_missing_weight: int = 0
    policy: MissingValuePolicy = MissingValuePolicy.REFUSE
    warnings: tuple[str, ...] = ()

    @property
    def dropped_rows(self) -> int:
        """Return how many rows were removed in total."""
        return self.requested_rows - self.retained_rows

    @property
    def retention(self) -> float:
        """Return the fraction of rows that survived, or ``0.0`` for an empty input."""
        if self.requested_rows == 0:
            return 0.0
        return self.retained_rows / self.requested_rows

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "dropped_missing_feature": self.dropped_missing_feature,
            "dropped_missing_target": self.dropped_missing_target,
            "dropped_missing_weight": self.dropped_missing_weight,
            "dropped_rows": self.dropped_rows,
            "policy": self.policy.value,
            "requested_rows": self.requested_rows,
            "retained_rows": self.retained_rows,
            "retention": round(self.retention, 6),
            "warnings": list(self.warnings),
        }

    def __str__(self) -> str:
        """Render the preparation as one operator-readable line."""
        return (
            f"{self.retained_rows}/{self.requested_rows} rows retained "
            f"({self.dropped_rows} dropped, policy {self.policy.value})"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SupervisedFrame:
    """An ordered design matrix and the target it is paired with.

    Attributes:
        features: The design matrix, shape ``(rows, width)``, column order matching
            :attr:`feature_schema`.
        target: The target vector, shape ``(rows,)``.
        feature_schema: What the columns are.
        target_schema: What the target is.
        rows: The dataset row index each observation came from, ascending. Carried so
            two partitions can be checked for overlap by identity rather than by
            assuming their slices were disjoint.
        timestamps: The instant each observation describes, where the caller supplied
            them. Used by the temporal-order check and by fold construction.
        weights: Per-observation sample weights, where the caller supplied them.
        partition: Which partition this frame is — ``"train"``, ``"validation"``,
            ``"test"`` or a caller's own name.
        preparation: What building it cost.

    Raises:
        ModelSpecError: If the shapes disagree, if the matrix width does not match the
            schema, if the row indices are not ascending, or if a weight is negative.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> frame = SupervisedFrame(
        ...     features=np.array([[1.0, 2.0], [3.0, 4.0]]),
        ...     target=np.array([0.5, 1.5]),
        ...     feature_schema=FeatureSchema(names=("a", "b")),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ...     rows=np.array([0, 1]),
        ... )
        >>> frame.row_count, frame.width
        (2, 2)
    """

    features: NDArray[np.float64]
    target: NDArray[np.float64]
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    rows: NDArray[np.int64] = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    timestamps: NDArray[np.datetime64] | None = None
    weights: NDArray[np.float64] | None = None
    partition: str = ""
    preparation: FramePreparation | None = None

    def __post_init__(self) -> None:  # noqa: C901 - one branch per invariant, and
        # each names a different way a frame can be silently wrong; collapsing them
        # would make the message say less than the check knows.
        """Validate the frame where it is built.

        Raises:
            ModelSpecError: If any shape, order or value invariant is broken.
        """
        expected_dimensions = 2
        if self.features.ndim != expected_dimensions:
            message = "a design matrix is two-dimensional"
            raise ModelSpecError(message, context={"shape": list(self.features.shape)})
        if self.target.ndim != 1:
            message = "a target is one-dimensional"
            raise ModelSpecError(message, context={"shape": list(self.target.shape)})
        if self.features.shape[0] != self.target.shape[0]:
            message = "the design matrix and the target must have the same number of rows"
            raise ModelSpecError(
                message,
                context={
                    "features": int(self.features.shape[0]),
                    "target": int(self.target.shape[0]),
                },
            )
        if self.features.shape[1] != self.feature_schema.width:
            message = "the design matrix width does not match the feature schema"
            raise ModelSpecError(
                message,
                context={
                    "width": int(self.features.shape[1]),
                    "schema_width": self.feature_schema.width,
                },
            )
        if self.rows.size and self.rows.size != self.features.shape[0]:
            message = "one row index is required per observation"
            raise ModelSpecError(
                message,
                context={"rows": int(self.rows.size), "observations": int(self.features.shape[0])},
            )
        if self.rows.size > 1 and bool(np.any(np.diff(self.rows) <= 0)):
            message = "row indices must be strictly ascending; this frame was reordered"
            raise ModelSpecError(message, context={"partition": self.partition})
        if self.timestamps is not None and self.timestamps.size != self.features.shape[0]:
            message = "one timestamp is required per observation"
            raise ModelSpecError(
                message,
                context={
                    "timestamps": int(self.timestamps.size),
                    "observations": int(self.features.shape[0]),
                },
            )
        if self.weights is not None:
            if self.weights.size != self.features.shape[0]:
                message = "one sample weight is required per observation"
                raise ModelSpecError(
                    message,
                    context={
                        "weights": int(self.weights.size),
                        "observations": int(self.features.shape[0]),
                    },
                )
            if bool(np.any(self.weights < 0.0)):
                message = "a sample weight cannot be negative"
                raise ModelSpecError(message, context={"partition": self.partition})

    @property
    def row_count(self) -> int:
        """Return how many observations the frame holds."""
        return int(self.features.shape[0])

    @property
    def width(self) -> int:
        """Return how many feature columns the frame holds."""
        return int(self.features.shape[1])

    @property
    def is_empty(self) -> bool:
        """Return whether the frame holds no observations."""
        return self.row_count == 0

    @property
    def cells(self) -> int:
        """Return rows times columns — what actually bounds memory."""
        return self.row_count * self.width

    def column(self, name: str) -> NDArray[np.float64]:
        """Return one feature column by name.

        Args:
            name: The feature's name.

        Returns:
            The column.

        Raises:
            ModelSpecError: If the schema does not hold the feature.
        """
        return self.features[:, self.feature_schema.position(name)]

    def with_features(
        self, features: NDArray[np.float64], schema: FeatureSchema | None = None
    ) -> SupervisedFrame:
        """Return a copy carrying a transformed design matrix.

        The one way a transform hands its output back, so that every other field —
        the target, the rows, the timestamps, the weights, the preparation account —
        travels with it unchanged and cannot be quietly dropped.

        Args:
            features: The transformed matrix.
            schema: The schema it now has, when a transform changed the columns.

        Returns:
            A new frame. This one is unchanged.

        Raises:
            ModelSpecError: If the result is not a valid frame.
        """
        return SupervisedFrame(
            features=features,
            target=self.target,
            feature_schema=schema if schema is not None else self.feature_schema,
            target_schema=self.target_schema,
            rows=self.rows,
            timestamps=self.timestamps,
            weights=self.weights,
            partition=self.partition,
            preparation=self.preparation,
        )

    def observed_classes(self) -> tuple[float, ...]:
        """Return the distinct target values present, ascending.

        Returns:
            The values. Called on a **training** frame to resolve a classification's
            class labels: calling it on a test frame and using the answer to fit would
            be reading the held-out target, which is why nothing in this package does
            that for the caller.
        """
        if self.is_empty:
            return ()
        finite = self.target[np.isfinite(self.target)]
        return tuple(float(value) for value in np.unique(finite))

    def fingerprint(self) -> str:
        """Return the digest of the frame's content.

        Returns:
            The digest over the schemas, the row indices, the matrix and the target.
            Values are rounded to twelve decimal places first, so that a frame rebuilt
            through a different but mathematically equivalent path fingerprints
            identically rather than differing in the last bit.
        """
        return hash_value(
            {
                "features": np.round(self.features, 12).tolist(),
                "feature_schema": self.feature_schema.schema_id,
                "kind": "ml-supervised-frame",
                "partition": self.partition,
                "rows": self.rows.tolist(),
                "target": np.round(self.target, 12).tolist(),
                "target_schema": self.target_schema.describe(),
                "weights": None if self.weights is None else np.round(self.weights, 12).tolist(),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, without the values.

        Returns:
            The shape, the schemas, the row span and the preparation account. The
            matrix itself is not rendered: a frame is frequently a million numbers, and
            the fingerprint is what a reader is checking.
        """
        return {
            "cells": self.cells,
            "feature_schema": self.feature_schema.describe(),
            "fingerprint": self.fingerprint(),
            "has_timestamps": self.timestamps is not None,
            "has_weights": self.weights is not None,
            "partition": self.partition,
            "preparation": self.preparation.describe() if self.preparation else None,
            "row_count": self.row_count,
            "row_span": ([int(self.rows[0]), int(self.rows[-1])] if self.rows.size else []),
            "target_schema": self.target_schema.describe(),
            "width": self.width,
        }

    def __len__(self) -> int:
        """Return how many observations the frame holds."""
        return self.row_count

    def __str__(self) -> str:
        """Render the frame as its shape and partition."""
        label = self.partition or "unnamed"
        return f"{label}: {self.row_count} x {self.width}"


def build_frame(
    dataset: Dataset,
    *,
    feature_schema: FeatureSchema,
    target_schema: TargetSchema,
    rows: slice | Sequence[int] | NDArray[np.int64],
    partition: str = "",
    policy: MissingValuePolicy = MissingValuePolicy.REFUSE,
    weights: Mapping[str, Any] | None = None,
) -> SupervisedFrame:
    """Assemble a supervised frame from a Module 017 dataset.

    Args:
        dataset: The dataset to read.
        feature_schema: Which columns, in which order.
        target_schema: Which column is the target.
        rows: Which dataset rows this partition holds — a slice from
            :meth:`~aqrp.datasets.splits.SplitPlan.rows_of`, or explicit indices.
        partition: What to call the partition on the frame.
        policy: What to do about missing values. ``REFUSE`` by default, deliberately:
            the permissive behaviour has to be asked for.
        weights: The sample-weight column, as ``{"column": name}``, when the caller
            wants one. Read from the dataset like any other column and subject to the
            same missing-value policy.

    Returns:
        The frame, with a :class:`FramePreparation` recording exactly what was removed.

    Raises:
        ModelSpecError: If a named column is absent, if the policy is ``REFUSE`` and a
            value is missing, if the policy is ``IMPUTE`` (which the pipeline's
            transform stage performs, not this function), or if the resulting frame is
            invalid.

    Example:
        >>> # See docs/ML.md for a worked example against a real dataset.
        >>> MissingValuePolicy.REFUSE.value
        'refuse'
    """
    index = _resolve_rows(dataset, rows)
    names = feature_schema.names
    missing_columns = sorted({name for name in (*names, target_schema.name) if name not in dataset})
    if missing_columns:
        message = "the dataset does not hold every named column"
        raise ModelSpecError(message, context={"missing": missing_columns})

    matrix = np.column_stack([dataset[name][index] for name in names]).astype(
        np.float64, copy=False
    )
    values = dataset[target_schema.name][index].astype(np.float64, copy=False)
    weight_column = str((weights or {}).get("column", ""))
    weight_values: NDArray[np.float64] | None = None
    if weight_column:
        if weight_column not in dataset:
            message = "the dataset does not hold the sample-weight column"
            raise ModelSpecError(message, context={"column": weight_column})
        weight_values = dataset[weight_column][index].astype(np.float64, copy=False)

    finite_features = np.all(np.isfinite(matrix), axis=1)
    finite_target = np.isfinite(values)
    finite_weight = (
        np.isfinite(weight_values) if weight_values is not None else np.ones(index.size, dtype=bool)
    )

    if policy is MissingValuePolicy.REFUSE:
        complete = finite_features & finite_target & finite_weight
        if not bool(np.all(complete)):
            message = (
                "the partition holds missing values and the policy is REFUSE; declare "
                "DROP_ROWS to remove and count them, or IMPUTE with a fitted imputer"
            )
            raise ModelSpecError(
                message,
                context={
                    "partition": partition,
                    "missing_feature_rows": int(np.sum(~finite_features)),
                    "missing_target_rows": int(np.sum(~finite_target)),
                    "missing_weight_rows": int(np.sum(~finite_weight)),
                },
            )
        kept = np.ones(index.size, dtype=bool)
    elif policy is MissingValuePolicy.IMPUTE:
        # A target hole is never imputed - imputing a target is inventing the answer -
        # and neither is a weight, so those rows go. Feature holes are left in place
        # for the pipeline's transform stage, which fills them from training
        # statistics alone.
        kept = finite_target & finite_weight
    else:
        kept = finite_features & finite_target & finite_weight

    dropped = ~kept
    selected = index[kept]
    preparation = FramePreparation(
        requested_rows=int(index.size),
        retained_rows=int(np.sum(kept)),
        dropped_missing_feature=int(np.sum(dropped & ~finite_features)),
        dropped_missing_target=int(np.sum(dropped & ~finite_target)),
        dropped_missing_weight=int(np.sum(dropped & ~finite_weight)),
        policy=policy,
        warnings=(
            ("feature holes were left in place for the transform stage to impute",)
            if policy is MissingValuePolicy.IMPUTE and not bool(np.all(finite_features))
            else ()
        ),
    )
    return SupervisedFrame(
        features=matrix[kept],
        target=values[kept],
        feature_schema=feature_schema,
        target_schema=target_schema,
        rows=selected.astype(np.int64, copy=False),
        timestamps=dataset.timestamps[selected] if dataset.timestamps.size else None,
        weights=None if weight_values is None else weight_values[kept],
        partition=partition,
        preparation=preparation,
    )


def _resolve_rows(
    dataset: Dataset, rows: slice | Sequence[int] | NDArray[np.int64]
) -> NDArray[np.int64]:
    """Return the row indices a partition selector names.

    Args:
        dataset: The dataset being read.
        rows: A slice or explicit indices.

    Returns:
        Ascending row indices as an integer array.

    Raises:
        ModelSpecError: If explicit indices are not strictly ascending, or if any index
            is outside the dataset. Ascending order is required rather than sorted for
            the caller, because a caller who handed unordered indices has shuffled
            temporal data and needs to know rather than be tidied up after.
    """
    total = len(dataset)
    if isinstance(rows, slice):
        return np.arange(*rows.indices(total), dtype=np.int64)
    index = np.asarray(rows, dtype=np.int64)
    if index.size > 1 and bool(np.any(np.diff(index) <= 0)):
        message = (
            "row indices must be strictly ascending; unordered indices would shuffle "
            "temporal data, and this module never reorders observations for a caller"
        )
        raise ModelSpecError(message, context={"count": int(index.size)})
    if index.size and (int(index.min()) < 0 or int(index.max()) >= total):
        message = "a row index falls outside the dataset"
        raise ModelSpecError(
            message,
            context={"min": int(index.min()), "max": int(index.max()), "rows": total},
        )
    return index
