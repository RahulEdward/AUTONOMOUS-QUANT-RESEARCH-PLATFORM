"""Preprocessing that learns from the training partition and from nowhere else.

Five transforms and one pipeline. The transforms are ordinary: standardise, rescale,
impute, clip, select. The discipline around them is the point.

**Fit on train, apply to everything.** A transform has two operations and they are not
symmetric. :meth:`Transformer.fit` learns parameters — a mean, a quantile, a fill
value — and may only ever see the training partition. :meth:`Transformer.apply` uses
those parameters and is what the validation and test partitions get. A standardiser
fitted separately on the test partition would centre it on its own mean, which quietly
tells the model what the test period's average looked like; the resulting score is
better than the model deserves and nothing in the numbers says so.

:class:`TransformPipeline` enforces this rather than documenting it. It has
:meth:`~TransformPipeline.fit` and :meth:`~TransformPipeline.apply`, the fitted
pipeline records **which partition it was fitted on**, and applying a pipeline fitted
on anything but the training partition is refused by
:class:`~aqrp.ml.enums.LeakageKind.TRANSFORM_FITTED_ON_HELD_OUT`.

**Every transform is deterministic and fingerprinted.** No transform here samples, and
the pipeline's identity covers the ordered list of steps and their declared
parameters — ordered, because standardising then clipping is not clipping then
standardising, and an identity that treated them as equal would let a cache serve one
for the other.

**Selection is not search.** :class:`Selector` keeps exactly the columns the caller
named. Nothing in this module computes which features are worth keeping, ranks them by
anything, or drops one because it looked unhelpful. That is feature selection, it is a
search over subsets, and it belongs to a module that records how many subsets it tried.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import numpy as np

from aqrp.ml.enums import TransformKind
from aqrp.ml.errors import TransformError
from aqrp.ml.identity import canonical_payload, transform_identity
from aqrp.ml.schema import FeatureSchema
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

__all__ = [
    "Clipper",
    "FittedPipeline",
    "FittedTransform",
    "Imputer",
    "MinMaxScaler",
    "Selector",
    "Standardizer",
    "TransformPipeline",
    "Transformer",
]

#: Values below this are treated as zero when dividing by a scale. A column whose
#: training standard deviation is smaller than this is constant for modelling
#: purposes, and dividing by it would turn floating-point noise into a feature with
#: enormous magnitude.
SCALE_FLOOR = 1e-12


@runtime_checkable
class Transformer(Protocol):
    """Learns parameters from a training matrix and applies them to any matrix."""

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        ...

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration, canonical and JSON-serialisable."""
        ...

    def fit(self, matrix: NDArray[np.float64], schema: FeatureSchema) -> FittedTransform:
        """Learn from the **training** matrix.

        Args:
            matrix: The training partition's design matrix.
            schema: What its columns are.

        Returns:
            The fitted transform, holding the learned parameters.

        Raises:
            TransformError: If the matrix cannot support the transform.
        """
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedTransform:
    """One transform with its learned parameters, ready to apply.

    Attributes:
        kind: What the transform does.
        parameters: The declared configuration.
        state: What was learned from the training partition.
        input_schema: The schema the transform was fitted against.
        output_schema: The schema it produces. Differs from the input only for
            :class:`Selector`.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.schema import FeatureSchema
        >>> schema = FeatureSchema(names=("a", "b"))
        >>> fitted = Standardizer().fit(np.array([[0.0, 1.0], [2.0, 3.0]]), schema)
        >>> fitted.apply(np.array([[1.0, 2.0]])).round(6).tolist()
        [[0.0, 0.0]]
    """

    kind: TransformKind
    parameters: Mapping[str, Any] = field(default_factory=dict)
    state: Mapping[str, Any] = field(default_factory=dict)
    input_schema: FeatureSchema | None = None
    output_schema: FeatureSchema | None = None

    def apply(self, matrix: NDArray[np.float64]) -> NDArray[np.float64]:
        """Apply the learned parameters to any matrix.

        Args:
            matrix: A design matrix with the same columns the transform was fitted
                against.

        Returns:
            The transformed matrix. A new array; the input is not modified.

        Raises:
            TransformError: If the matrix width does not match what was fitted.
        """
        expected = self.input_schema.width if self.input_schema else matrix.shape[1]
        if matrix.shape[1] != expected:
            message = "the matrix width does not match the width this transform was fitted on"
            raise TransformError(
                message,
                context={
                    "kind": self.kind.value,
                    "expected": expected,
                    "received": int(matrix.shape[1]),
                },
            )
        return _apply(self.kind, matrix, self.state, self.parameters)

    def fingerprint(self) -> str:
        """Return the digest of the transform and everything it learned."""
        return hash_value(
            {
                "kind": self.kind.value,
                "parameters": dict(sorted(self.parameters.items())),
                "register": "ml-fitted-transform",
                "state": _roundable(self.state),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view, learned state included."""
        return {
            "fingerprint": self.fingerprint(),
            "kind": self.kind.value,
            "output_schema": self.output_schema.describe() if self.output_schema else None,
            "parameters": dict(sorted(self.parameters.items())),
            "state": _roundable(self.state),
        }

    def __str__(self) -> str:
        """Render the transform as its kind."""
        return self.kind.value


@dataclass(frozen=True, slots=True, kw_only=True)
class Standardizer:
    """Centre on the training mean and scale by the training standard deviation.

    Example:
        >>> Standardizer().kind.value
        'standardize'
    """

    with_mean: bool = True
    with_scale: bool = True

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        return TransformKind.STANDARDIZE

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {"with_mean": self.with_mean, "with_scale": self.with_scale}

    def fit(self, matrix: NDArray[np.float64], schema: FeatureSchema) -> FittedTransform:
        """Learn the training mean and standard deviation of each column.

        Args:
            matrix: The training partition's design matrix.
            schema: What its columns are.

        Returns:
            The fitted transform.

        Raises:
            TransformError: If the matrix holds no rows.
        """
        _require_rows(matrix, self.kind)
        centre = np.nanmean(matrix, axis=0) if self.with_mean else np.zeros(matrix.shape[1])
        scale = np.nanstd(matrix, axis=0) if self.with_scale else np.ones(matrix.shape[1])
        scale = np.where(scale < SCALE_FLOOR, 1.0, scale)
        return FittedTransform(
            kind=self.kind,
            parameters=self.parameters(),
            state={"centre": centre.tolist(), "scale": scale.tolist()},
            input_schema=schema,
            output_schema=schema,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MinMaxScaler:
    """Rescale each column to a declared range using training bounds.

    Example:
        >>> MinMaxScaler().parameters()["lower"]
        0.0
    """

    lower: float = 0.0
    upper: float = 1.0

    def __post_init__(self) -> None:
        """Validate the range.

        Raises:
            TransformError: If the range is empty or inverted.
        """
        if not self.upper > self.lower:
            message = "a rescaling range must be non-empty and ascending"
            raise TransformError(message, context={"lower": self.lower, "upper": self.upper})

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        return TransformKind.MINMAX

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {"lower": self.lower, "upper": self.upper}

    def fit(self, matrix: NDArray[np.float64], schema: FeatureSchema) -> FittedTransform:
        """Learn each column's training minimum and maximum.

        Args:
            matrix: The training partition's design matrix.
            schema: What its columns are.

        Returns:
            The fitted transform.

        Raises:
            TransformError: If the matrix holds no rows.

        Note:
            Values outside the training range are **not** clipped on apply. A test
            value above every training value maps above :attr:`upper`, and that is the
            honest rendering: the model is being asked about a region it never saw, and
            silently clipping would hide that fact.
        """
        _require_rows(matrix, self.kind)
        low = np.nanmin(matrix, axis=0)
        high = np.nanmax(matrix, axis=0)
        span = np.where((high - low) < SCALE_FLOOR, 1.0, high - low)
        return FittedTransform(
            kind=self.kind,
            parameters=self.parameters(),
            state={"low": low.tolist(), "span": span.tolist()},
            input_schema=schema,
            output_schema=schema,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Imputer:
    """Fill missing feature values with a statistic of the training partition.

    Example:
        >>> Imputer().parameters()["statistic"]
        'mean'
    """

    statistic: str = "mean"

    def __post_init__(self) -> None:
        """Validate the statistic.

        Raises:
            TransformError: If the statistic is not one of ``mean``, ``median`` or
                ``zero``.
        """
        allowed = {"mean", "median", "zero"}
        if self.statistic not in allowed:
            message = "an imputer fills with the mean, the median or zero"
            raise TransformError(
                message, context={"statistic": self.statistic, "allowed": sorted(allowed)}
            )

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        return TransformKind.IMPUTE

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {"statistic": self.statistic}

    def fit(self, matrix: NDArray[np.float64], schema: FeatureSchema) -> FittedTransform:
        """Learn each column's fill value from the training partition.

        Args:
            matrix: The training partition's design matrix.
            schema: What its columns are.

        Returns:
            The fitted transform.

        Raises:
            TransformError: If the matrix holds no rows, or a column is entirely
                missing in the training partition — there is no statistic to learn, and
                filling it with zero would invent a value.
        """
        _require_rows(matrix, self.kind)
        finite = np.isfinite(matrix)
        empty = np.where(~finite.any(axis=0))[0]
        if empty.size and self.statistic != "zero":
            message = (
                "a feature column is entirely missing in the training partition, so "
                "there is no statistic to impute from"
            )
            raise TransformError(
                message,
                context={
                    "columns": [schema.names[index] for index in empty.tolist()],
                    "statistic": self.statistic,
                },
            )
        with np.errstate(invalid="ignore"):
            if self.statistic == "mean":
                fill = np.nanmean(np.where(finite, matrix, np.nan), axis=0)
            elif self.statistic == "median":
                fill = np.nanmedian(np.where(finite, matrix, np.nan), axis=0)
            else:
                fill = np.zeros(matrix.shape[1])
        fill = np.where(np.isfinite(fill), fill, 0.0)
        return FittedTransform(
            kind=self.kind,
            parameters=self.parameters(),
            state={"fill": fill.tolist()},
            input_schema=schema,
            output_schema=schema,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Clipper:
    """Bound values to training quantiles.

    Example:
        >>> Clipper().parameters()["lower_quantile"]
        0.01
    """

    lower_quantile: float = 0.01
    upper_quantile: float = 0.99

    def __post_init__(self) -> None:
        """Validate the quantiles.

        Raises:
            TransformError: If either is outside ``[0, 1]`` or they are not ascending.
        """
        for name, value in (
            ("lower_quantile", self.lower_quantile),
            ("upper_quantile", self.upper_quantile),
        ):
            if not 0.0 <= value <= 1.0:
                message = "a quantile lies in [0, 1]"
                raise TransformError(message, context={"field": name, "value": value})
        if not self.upper_quantile > self.lower_quantile:
            message = "the upper quantile must exceed the lower one"
            raise TransformError(
                message,
                context={"lower": self.lower_quantile, "upper": self.upper_quantile},
            )

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        return TransformKind.CLIP

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {
            "lower_quantile": self.lower_quantile,
            "upper_quantile": self.upper_quantile,
        }

    def fit(self, matrix: NDArray[np.float64], schema: FeatureSchema) -> FittedTransform:
        """Learn each column's training quantile bounds.

        Args:
            matrix: The training partition's design matrix.
            schema: What its columns are.

        Returns:
            The fitted transform.

        Raises:
            TransformError: If the matrix holds no rows.
        """
        _require_rows(matrix, self.kind)
        with np.errstate(invalid="ignore"):
            low = np.nanquantile(matrix, self.lower_quantile, axis=0)
            high = np.nanquantile(matrix, self.upper_quantile, axis=0)
        return FittedTransform(
            kind=self.kind,
            parameters=self.parameters(),
            state={
                "low": np.where(np.isfinite(low), low, -np.inf).tolist(),
                "high": np.where(np.isfinite(high), high, np.inf).tolist(),
            },
            input_schema=schema,
            output_schema=schema,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Selector:
    """Keep exactly the columns the caller named.

    **Selection, never search.** The names come from the specification. Nothing here
    computes which features are worth keeping, scores them, ranks them or drops one
    because it looked unhelpful — that is a search over subsets, and a search that does
    not record how many subsets it tried produces a model whose apparent skill is
    partly the selection.

    Example:
        >>> Selector(names=("a",)).parameters()["names"]
        ['a']
    """

    names: tuple[str, ...]

    def __post_init__(self) -> None:
        """Validate the selection.

        Raises:
            TransformError: If no column is named.
        """
        if not self.names:
            message = "a selector must name at least one column"
            raise TransformError(message, context={"field": "names"})

    @property
    def kind(self) -> TransformKind:
        """Return what this transform does."""
        return TransformKind.SELECT

    def parameters(self) -> dict[str, Any]:
        """Return the declared configuration."""
        return {"names": list(self.names)}

    def fit(
        self,
        matrix: NDArray[np.float64],  # noqa: ARG002 - the Transformer protocol's signature
        schema: FeatureSchema,
    ) -> FittedTransform:
        """Resolve the named columns to positions.

        Args:
            matrix: Unused. A selector resolves names against the schema, so it needs
                no values - but it takes the argument because every transform has one
                signature, and a protocol with two shapes is a protocol callers get
                wrong.
            schema: What its columns are.

        Returns:
            The fitted transform, whose output schema holds only the named columns, in
            the order the caller named them.

        Raises:
            TransformError: If a named column is not in the schema.
        """
        missing = sorted(set(self.names) - set(schema.names))
        if missing:
            message = "the selector names a column the schema does not hold"
            raise TransformError(
                message, context={"missing": missing, "available": list(schema.names)}
            )
        positions = [schema.position(name) for name in self.names]
        return FittedTransform(
            kind=self.kind,
            parameters=self.parameters(),
            state={"positions": positions},
            input_schema=schema,
            output_schema=FeatureSchema(
                names=self.names,
                fingerprints={
                    name: schema.fingerprints[name]
                    for name in self.names
                    if name in schema.fingerprints
                },
                roles={name: schema.roles[name] for name in self.names if name in schema.roles},
                horizons={
                    name: schema.horizons[name] for name in self.names if name in schema.horizons
                },
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TransformPipeline:
    """An ordered list of transforms, fitted together on one partition.

    Attributes:
        steps: The transforms, in the order they are applied.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.schema import FeatureSchema
        >>> pipeline = TransformPipeline(steps=(Standardizer(),))
        >>> pipeline.transform_id.startswith("tx-")
        True
        >>> TransformPipeline().transform_id != pipeline.transform_id
        True
    """

    steps: tuple[Transformer, ...] = ()

    @property
    def transform_id(self) -> str:
        """Return the pipeline's identity.

        Returns:
            The ``tx-`` identifier, over the ordered steps and their declared
            parameters. Order-sensitive on purpose.
        """
        return transform_identity(
            [{"kind": step.kind.value, "parameters": step.parameters()} for step in self.steps]
        )

    @property
    def is_empty(self) -> bool:
        """Return whether the pipeline does nothing."""
        return not self.steps

    def fit(
        self,
        matrix: NDArray[np.float64],
        schema: FeatureSchema,
        *,
        partition: str = "train",
    ) -> FittedPipeline:
        """Learn every step's parameters from one partition, in order.

        Each step is fitted on the output of the steps before it, which is what makes
        the pipeline's behaviour equal to applying them one at a time.

        Args:
            matrix: The partition's design matrix.
            schema: What its columns are.
            partition: Which partition this is. **Recorded on the fitted pipeline**, so
                that a pipeline fitted on anything but the training partition can be
                refused rather than silently used.

        Returns:
            The fitted pipeline.

        Raises:
            TransformError: If any step cannot be fitted.
        """
        fitted: list[FittedTransform] = []
        current, current_schema = matrix, schema
        for step in self.steps:
            step_fitted = step.fit(current, current_schema)
            fitted.append(step_fitted)
            current = step_fitted.apply(current)
            current_schema = step_fitted.output_schema or current_schema
        return FittedPipeline(
            transform_id=self.transform_id,
            steps=tuple(fitted),
            input_schema=schema,
            output_schema=current_schema,
            fitted_on=partition,
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "step_count": len(self.steps),
            "steps": [
                {"kind": step.kind.value, "parameters": step.parameters()} for step in self.steps
            ],
            "transform_id": self.transform_id,
        }

    def __len__(self) -> int:
        """Return how many steps the pipeline holds."""
        return len(self.steps)

    def __str__(self) -> str:
        """Render the pipeline as its ordered kinds."""
        return " -> ".join(step.kind.value for step in self.steps) or "identity"


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedPipeline:
    """A pipeline with every step's parameters learned, and where they came from.

    Attributes:
        transform_id: The pipeline's declared identity.
        steps: The fitted steps, in order.
        input_schema: The schema the pipeline expects.
        output_schema: The schema it produces.
        fitted_on: Which partition the parameters were learned from. The field the
            leakage check reads: anything but the training partition is a finding.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.schema import FeatureSchema
        >>> schema = FeatureSchema(names=("a",))
        >>> fitted = TransformPipeline(steps=(Standardizer(),)).fit(
        ...     np.array([[0.0], [2.0]]), schema
        ... )
        >>> fitted.fitted_on
        'train'
        >>> fitted.apply(np.array([[1.0]])).round(6).tolist()
        [[0.0]]
    """

    transform_id: str
    steps: tuple[FittedTransform, ...] = ()
    input_schema: FeatureSchema | None = None
    output_schema: FeatureSchema | None = None
    fitted_on: str = "train"

    def apply(self, matrix: NDArray[np.float64]) -> NDArray[np.float64]:
        """Apply every fitted step, in order.

        Args:
            matrix: A design matrix with the columns the pipeline was fitted against.

        Returns:
            The transformed matrix.

        Raises:
            TransformError: If a step's width expectation is not met.
        """
        current = matrix
        for step in self.steps:
            current = step.apply(current)
        return current

    def fingerprint(self) -> str:
        """Return the digest of the pipeline and everything it learned."""
        return hash_value(
            {
                "fitted_on": self.fitted_on,
                "kind": "ml-fitted-pipeline",
                "steps": [step.fingerprint() for step in self.steps],
                "transform_id": self.transform_id,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "fingerprint": self.fingerprint(),
            "fitted_on": self.fitted_on,
            "input_schema": self.input_schema.describe() if self.input_schema else None,
            "output_schema": self.output_schema.describe() if self.output_schema else None,
            "steps": [step.describe() for step in self.steps],
            "transform_id": self.transform_id,
        }

    def __len__(self) -> int:
        """Return how many steps the pipeline holds."""
        return len(self.steps)

    def __str__(self) -> str:
        """Render the pipeline as its size and origin."""
        return f"{len(self.steps)} step(s), fitted on {self.fitted_on!r}"


def _require_rows(matrix: NDArray[np.float64], kind: TransformKind) -> None:
    """Refuse to fit a transform on an empty matrix.

    Args:
        matrix: The candidate training matrix.
        kind: What the transform does, for the message.

    Raises:
        TransformError: If the matrix holds no rows.
    """
    if matrix.shape[0] == 0:
        message = "a transform cannot be fitted on an empty partition"
        raise TransformError(message, context={"kind": kind.value})


def _apply(
    kind: TransformKind,
    matrix: NDArray[np.float64],
    state: Mapping[str, Any],
    parameters: Mapping[str, Any],
) -> NDArray[np.float64]:
    """Apply one transform's learned state to a matrix.

    Args:
        kind: What the transform does.
        matrix: The matrix to transform.
        state: What the transform learned.
        parameters: What it was configured with.

    Returns:
        A new transformed matrix.

    Raises:
        TransformError: If the kind is not one this module implements.
    """
    if kind is TransformKind.STANDARDIZE:
        centre = np.asarray(state["centre"], dtype=np.float64)
        scale = np.asarray(state["scale"], dtype=np.float64)
        return (matrix - centre) / scale
    if kind is TransformKind.MINMAX:
        low = np.asarray(state["low"], dtype=np.float64)
        span = np.asarray(state["span"], dtype=np.float64)
        lower = float(parameters.get("lower", 0.0))
        upper = float(parameters.get("upper", 1.0))
        return lower + ((matrix - low) / span) * (upper - lower)
    if kind is TransformKind.IMPUTE:
        fill = np.asarray(state["fill"], dtype=np.float64)
        return np.where(np.isfinite(matrix), matrix, fill)
    if kind is TransformKind.CLIP:
        low = np.asarray(state["low"], dtype=np.float64)
        high = np.asarray(state["high"], dtype=np.float64)
        return np.clip(matrix, low, high)
    if kind is TransformKind.SELECT:
        positions = list(state["positions"])
        return matrix[:, positions]
    # Unreachable while TransformKind has five members and all five are handled above;
    # reachable the moment somebody adds a sixth and forgets this table. Refusing beats
    # returning the matrix unchanged, which would silently skip the transform.
    message = "this build does not implement that transform kind"  # type: ignore[unreachable]
    raise TransformError(message, context={"kind": kind.value})


def _roundable(state: Mapping[str, Any]) -> dict[str, Any]:
    """Return a transform's learned state with floats rounded for fingerprinting.

    Args:
        state: What the transform learned.

    Returns:
        The same mapping with every float rounded to twelve decimal places, so that a
        pipeline refitted through a different but mathematically equivalent path
        fingerprints identically rather than differing in the last bit.
    """
    rounded: dict[str, Any] = {}
    for key, value in sorted(state.items()):
        if isinstance(value, list):
            rounded[key] = [
                round(float(item), 12) if isinstance(item, (int, float)) else item for item in value
            ]
        elif isinstance(value, float):
            rounded[key] = round(value, 12)
        else:
            rounded[key] = value
    canonical_payload(rounded, field="state")
    return rounded
