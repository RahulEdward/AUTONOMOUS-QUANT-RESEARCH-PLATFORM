"""The seven stages, in order, each doing its own job and nobody else's.

``DATASET → VALIDATION → TRANSFORM → FIT → PREDICT → EVALUATE → ARTIFACT``

The stages are separated because each one is a place where the previous stage's
mistake becomes invisible. A transform that also fitted would hide which partition it
learned from. A fit that also evaluated would have the held-out target in scope. An
evaluate that also selected would turn a measurement into an objective. Keeping them
apart is what makes each of those a structural impossibility rather than a discipline.

**What each stage may see.**

*DATASET* assembles the frames from a Module 017 dataset and records what building them
cost in observations. It sees the whole dataset and produces named partitions.

*VALIDATION* runs the structural leakage checks over the schemas and the partitions.
It sees the frames' *shapes and indices* — never their values — because leakage is a
property of what was arranged, not of what the numbers happen to be. It also records
the Module 018 report the caller supplied; it does not run one, and it does not judge
one. Module 018 already decided whether the dataset can be trusted.

*TRANSFORM* fits the preprocessing pipeline on the **training partition alone** and
applies it to every partition. This is the stage the whole leakage layer exists to
protect, and the fitted pipeline records which partition it learned from so the claim is
checkable rather than asserted.

*FIT* is handed the transformed training matrix and the training target. It is handed
nothing else. The held-out frames exist on the request; they are not passed here.

*PREDICT* runs the fitted model over every partition, including the training one —
because a training-set measurement next to a held-out one is how overfitting becomes
visible, and omitting it hides the comparison.

*EVALUATE* measures each partition's predictions against its observations, separately,
and merges nothing.

*ARTIFACT* assembles the immutable record: identity, configuration, parameters,
schemas, transform state, dataset and split identities, seed, determinism, provenance.

**Failure produces a result, not an exception.** A refused fit, a leakage finding, a
singular matrix — each is caught, recorded with its reason, and returned as a
:class:`~aqrp.ml.result.FitResult`. A caller running forty fits over a walk-forward
wants the thirty-nine that worked.

**Nothing in this file loops over configurations.** :func:`fit` takes one request and
runs it once. There is no ``fit_many``, no ``fit_grid`` and no ``fit_folds`` that
selects; the caller who wants a fold-by-fold study calls :func:`fit` per fold and keeps
the results, which is one line of their code and a search that is visible in it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np  # noqa: TC002 - used at runtime by predict()

from aqrp.core.clock import SystemClock
from aqrp.core.errors import PlatformError
from aqrp.ml.artifact import ModelArtifact
from aqrp.ml.budget import ResourceLedger
from aqrp.ml.data import SupervisedFrame  # noqa: TC001 - constructed at runtime
from aqrp.ml.enums import FitState, LeakageKind, MissingValuePolicy
from aqrp.ml.errors import (
    ArtifactIncompatibleError,
    LeakageError,
    PredictionError,
    ResourceExhaustedError,
)
from aqrp.ml.evaluation import evaluate
from aqrp.ml.guard import check_spec
from aqrp.ml.identity import fit_identity
from aqrp.ml.leakage import LeakageFinding, LeakageReport, check_frames, check_schema
from aqrp.ml.models.registry import default_registry
from aqrp.ml.request import TRAINING_PARTITION
from aqrp.ml.result import FitResult, PredictionResult
from aqrp.ml.transforms import FittedPipeline  # noqa: TC001 - constructed at runtime

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

    from aqrp.core.clock import Clock
    from aqrp.ml.evaluation import EvaluationResult
    from aqrp.ml.models.registry import ModelRegistry
    from aqrp.ml.protocols import Predictor
    from aqrp.ml.request import FitRequest, PredictRequest

__all__ = ["STAGES", "fit", "predict", "restore"]

#: The seven stages, in the order they run. A constant rather than a comment, so a
#: caller reading a result can see which stage a failure came from and so the sequence
#: is checkable rather than implied.
STAGES: tuple[str, ...] = (
    "dataset",
    "validation",
    "transform",
    "fit",
    "predict",
    "evaluate",
    "artifact",
)


def fit(request: FitRequest, *, clock: Clock | None = None) -> FitResult:
    """Run one request through the seven stages.

    Args:
        request: What to fit, on which partitions, under which budget.
        clock: Where timestamps and elapsed time come from. Injected so a caller can
            drive a fit against a :class:`~aqrp.core.clock.FrozenClock`; no identity
            covers a clock either way.

    Returns:
        The complete account. A refused or failed fit returns a result carrying the
        reason and everything that did happen, rather than raising.

    Raises:
        ForbiddenCapabilityError: If the specification asks this layer to search. The
            one failure that is **not** turned into a result: a caller who asked for a
            hyperparameter search has made a category error about which module they are
            calling, and returning it as a fit outcome would bury that.

    Example:
        >>> # See docs/ML.md for a worked example against a real dataset.
        >>> STAGES[0], STAGES[-1]
        ('dataset', 'artifact')
    """
    check_spec(request.spec)
    ticker: Clock = clock or SystemClock()
    started = ticker.now().isoformat()
    ledger = ResourceLedger(request.budget, clock=ticker)
    registry = request.registry or default_registry()
    spec = request.spec.resolved(registry)

    identity = fit_identity(
        spec_id=spec.spec_id,
        transform_id=spec.transform_id,
        feature_schema_id=spec.feature_schema.schema_id,
        target=spec.target_schema.name,
        dataset_id=request.dataset_id,
        dataset_version=request.dataset_version,
        split_id=request.split_id,
        seed=spec.seed,
    )
    preparation = {
        name: frame.preparation
        for name, frame in (
            (TRAINING_PARTITION, request.train),
            *request.held_out.items(),
        )
        if frame.preparation is not None
    }

    # -- VALIDATION ------------------------------------------------------
    report = check_schema(spec.feature_schema, spec.target_schema).merge(
        check_frames(request.frames(), training_partition=TRAINING_PARTITION)
    )
    if not report.is_clean:
        return _refused(
            identity,
            report,
            preparation,
            ledger,
            reason=str(report.findings[0]),
            started_at=started,
            finished_at=ticker.now().isoformat(),
        )

    try:
        ledger.record_shape(rows=request.train.row_count, columns=request.train.width)
        # -- TRANSFORM ---------------------------------------------------
        fitted_pipeline = spec.transforms.fit(
            request.train.features,
            request.train.feature_schema,
            partition=TRAINING_PARTITION,
        )
        report = report.merge(_check_transform(fitted_pipeline))
        if not report.is_clean:
            return _refused(
                identity,
                report,
                preparation,
                ledger,
                reason=str(report.findings[-1]),
                started_at=started,
                finished_at=ticker.now().isoformat(),
            )
        transformed = _apply(fitted_pipeline, request)

        # -- FIT ---------------------------------------------------------
        model = spec.build(registry)
        train = transformed[TRAINING_PARTITION]
        predictor = model.fit(
            train.features,
            train.target,
            feature_schema=train.feature_schema,
            target_schema=train.target_schema,
            weights=train.weights,
            seed=spec.seed,
        )
        parameters = predictor.parameters()
        ledger.record_parameters(_parameter_count(parameters))
        ledger.record_iterations(int(parameters.get("iterations", 0)))

        # -- PREDICT and EVALUATE ---------------------------------------
        evaluations = _measure(predictor, transformed)

        # -- ARTIFACT ----------------------------------------------------
        artifact = ModelArtifact(
            fit_id=identity,
            model=spec.model,
            family=predictor.family,
            task=predictor.task,
            parameters=parameters,
            feature_schema=spec.feature_schema,
            target_schema=predictor.target_schema,
            hyperparameters=dict(spec.hyperparameters),
            transform_state=fitted_pipeline.describe(),
            dataset_id=request.dataset_id,
            dataset_version=request.dataset_version,
            split_id=request.split_id,
            seed=spec.seed,
            determinism=model.determinism,
            training_rows=train.row_count,
            provenance=dict(request.metadata),
            metadata={"validation_report": dict(request.validation_report)},
        )
    except PlatformError as error:
        return FitResult(
            state=(
                FitState.REFUSED
                if isinstance(error, (LeakageError, ResourceExhaustedError))
                else FitState.FAILED
            ),
            fit_id=identity,
            leakage=report,
            preparation=preparation,
            usage=ledger.snapshot(),
            errors=(f"{type(error).__name__}: {error}",),
            reason=f"{type(error).__name__}: {error}",
            started_at=started,
            finished_at=ticker.now().isoformat(),
        )

    exhausted = ledger.exceeded()
    warnings = _warnings(request, fitted_pipeline, exhausted)
    return FitResult(
        state=FitState.FITTED,
        fit_id=identity,
        artifact=artifact,
        leakage=report,
        evaluations=evaluations,
        preparation=preparation,
        usage=ledger.snapshot(),
        determinism=model.determinism,
        warnings=warnings,
        started_at=started,
        finished_at=ticker.now().isoformat(),
    )


def predict(request: PredictRequest) -> PredictionResult:
    """Run a fitted model over a matrix.

    Args:
        request: The artefact and the matrix.

    Returns:
        The predictions, with the model named and the schema recorded.

    Raises:
        ArtifactIncompatibleError: If the caller's asserted feature schema does not
            match the one the model was fitted against.
        PredictionError: If the model cannot be restored, or the matrix does not match.

    Example:
        >>> # See docs/ML.md for a worked example.
        >>> callable(predict)
        True
    """
    artifact = request.artifact
    if request.feature_schema_id and request.feature_schema_id != artifact.feature_schema.schema_id:
        message = (
            "this model was fitted against different columns; predicting on these "
            "would produce numbers that look normal and mean nothing"
        )
        raise ArtifactIncompatibleError(
            message,
            context={
                "artifact_id": artifact.artifact_id,
                "fitted_on": artifact.feature_schema.schema_id,
                "offered": request.feature_schema_id,
            },
        )
    predictor = restore(artifact, registry=request.registry)
    values = predictor.predict(request.features)
    probabilities: NDArray[np.float64] | None = None
    if request.probabilities:
        method = getattr(predictor, "predict_proba", None)
        if method is None:
            message = "this model produces no class probabilities"
            raise PredictionError(
                message,
                context={
                    "artifact_id": artifact.artifact_id,
                    "family": artifact.family.value,
                },
            )
        probabilities = method(request.features)
    return PredictionResult(
        artifact_id=artifact.artifact_id,
        predictions=values,
        probabilities=probabilities,
        classes=artifact.target_schema.classes,
        feature_schema_id=artifact.feature_schema.schema_id,
        row_count=int(request.features.shape[0]),
    )


def restore(artifact: ModelArtifact, *, registry: ModelRegistry | None = None) -> Predictor:
    """Rebuild a fitted model from its artefact.

    Args:
        artifact: The stored model.
        registry: Where the factory lives. The built-in catalogue when omitted.

    Returns:
        The fitted predictor.

    Raises:
        PredictionError: If the artefact's family is not one this build can restore.

    Note:
        Restoration is by **construction from recorded values**, never by deserialising
        code. The artefact names a registered model and holds a mapping of parameters;
        this function builds the matching fitted type and populates it. An artefact from
        an untrusted source can therefore do nothing worse than fail to restore.
    """
    del registry
    from aqrp.ml.enums import ModelFamily  # noqa: PLC0415 - avoids a load-time cycle
    from aqrp.ml.models.baseline import FittedBaseline  # noqa: PLC0415
    from aqrp.ml.models.linear import FittedLinear  # noqa: PLC0415
    from aqrp.ml.models.logistic import FittedLogistic  # noqa: PLC0415
    from aqrp.ml.models.tree import FittedTree  # noqa: PLC0415

    parameters = dict(artifact.parameters)
    if artifact.family is ModelFamily.BASELINE:
        return FittedBaseline(
            task=artifact.task,
            strategy=str(parameters.get("strategy", "mean")),
            constant=float(parameters["constant"]),
            feature_schema=artifact.feature_schema,
            target_schema=artifact.target_schema,
            training_rows=int(parameters.get("training_rows", 0)),
        )
    if artifact.family is ModelFamily.LINEAR:
        return FittedLinear(
            coefficients=tuple(float(item) for item in parameters["coefficients"]),
            intercept=float(parameters["intercept"]),
            feature_schema=artifact.feature_schema,
            target_schema=artifact.target_schema,
            hyperparameters_used=dict(parameters.get("hyperparameters", {})),
            training_rows=int(parameters.get("training_rows", 0)),
            iterations=int(parameters.get("iterations", 0)),
            converged=bool(parameters.get("converged", True)),
        )
    if artifact.family is ModelFamily.LOGISTIC:
        return FittedLogistic(
            coefficients=tuple(float(item) for item in parameters["coefficients"]),
            intercept=float(parameters["intercept"]),
            threshold=float(parameters.get("threshold", 0.5)),
            feature_schema=artifact.feature_schema,
            target_schema=artifact.target_schema,
            hyperparameters_used=dict(parameters.get("hyperparameters", {})),
            training_rows=int(parameters.get("training_rows", 0)),
            iterations=int(parameters.get("iterations", 0)),
            converged=bool(parameters.get("converged", True)),
        )
    if artifact.family is ModelFamily.TREE:
        return FittedTree(
            task=artifact.task,
            nodes=tuple(_node(item) for item in parameters["nodes"]),
            feature_schema=artifact.feature_schema,
            target_schema=artifact.target_schema,
            hyperparameters_used=dict(parameters.get("hyperparameters", {})),
            training_rows=int(parameters.get("training_rows", 0)),
        )
    message = (
        "this build cannot restore that model family; an external adapter restores its own models"
    )
    raise PredictionError(
        message,
        context={"family": artifact.family.value, "artifact_id": artifact.artifact_id},
    )


def _node(payload: Mapping[str, Any]) -> Any:
    """Rebuild one tree node from its document.

    Args:
        payload: A node description.

    Returns:
        The node.
    """
    from aqrp.ml.models.tree import TreeNode  # noqa: PLC0415

    if payload.get("kind") == "leaf":
        return TreeNode(
            feature=-1,
            value=float(payload.get("value", 0.0)),
            samples=int(payload.get("samples", 0)),
            impurity=float(payload.get("impurity", 0.0)),
            distribution=tuple(float(item) for item in payload.get("distribution", ())),
        )
    return TreeNode(
        feature=int(payload["feature"]),
        threshold=float(payload["threshold"]),
        samples=int(payload.get("samples", 0)),
        impurity=float(payload.get("impurity", 0.0)),
        left=int(payload["left"]),
        right=int(payload["right"]),
    )


def _apply(pipeline: FittedPipeline, request: FitRequest) -> dict[str, SupervisedFrame]:
    """Apply the fitted pipeline to every partition.

    Args:
        pipeline: The pipeline, fitted on the training partition.
        request: The request holding the partitions.

    Returns:
        The transformed frames, by partition name. The training partition is
        transformed by the **same fitted pipeline** as the others — not refitted — which
        is what makes the training measurement comparable with the held-out ones.
    """
    transformed: dict[str, SupervisedFrame] = {}
    for name, frame in (
        (TRAINING_PARTITION, request.train),
        *request.held_out.items(),
    ):
        transformed[name] = frame.with_features(
            pipeline.apply(frame.features), pipeline.output_schema
        )
    return transformed


def _measure(
    predictor: Predictor, frames: Mapping[str, SupervisedFrame]
) -> dict[str, EvaluationResult]:
    """Predict and evaluate on every partition, separately.

    Args:
        predictor: The fitted model.
        frames: The transformed partitions.

    Returns:
        One evaluation per partition. The **training** partition is measured too: a
        training figure beside a held-out one is how overfitting becomes visible, and
        omitting it hides the comparison a reader most needs.
    """
    measured: dict[str, EvaluationResult] = {}
    for name, frame in sorted(frames.items()):
        if frame.is_empty:
            continue
        predictions = predictor.predict(frame.features)
        probabilities = None
        method = getattr(predictor, "predict_proba", None)
        if method is not None and predictor.task.is_classification:
            probabilities = method(frame.features)
        measured[name] = evaluate(
            frame.target,
            predictions,
            task=predictor.task,
            partition=name,
            probabilities=probabilities,
            classes=predictor.target_schema.classes,
        )
    return measured


def _check_transform(pipeline: FittedPipeline) -> LeakageReport:
    """Refuse a pipeline that learned from anything but the training partition.

    Args:
        pipeline: The fitted pipeline.

    Returns:
        The report. Clean when the pipeline records the training partition as its
        origin, and holding a
        :class:`~aqrp.ml.enums.LeakageKind.TRANSFORM_FITTED_ON_HELD_OUT` finding
        otherwise.
    """
    findings: list[LeakageFinding] = []
    if pipeline.fitted_on != TRAINING_PARTITION:
        findings.append(
            LeakageFinding(
                kind=LeakageKind.TRANSFORM_FITTED_ON_HELD_OUT,
                detail=(
                    f"the transform pipeline learned its parameters from "
                    f"{pipeline.fitted_on!r} rather than the training partition"
                ),
                partitions=(pipeline.fitted_on,),
            )
        )
    return LeakageReport(findings=tuple(findings), checks=("transform_fitted_on_held_out",))


def _refused(
    identity: str,
    report: LeakageReport,
    preparation: Mapping[str, Any],
    ledger: ResourceLedger,
    *,
    reason: str,
    started_at: str,
    finished_at: str,
) -> FitResult:
    """Return a refused result carrying everything that did happen.

    Args:
        identity: The fit identity, computable before the solver ran.
        report: What the leakage checks found.
        preparation: What building each frame cost.
        ledger: What was consumed before the refusal.
        reason: Why the fit was refused.
        started_at: When it started.
        finished_at: When it ended.

    Returns:
        The result.
    """
    return FitResult(
        state=FitState.REFUSED,
        fit_id=identity,
        leakage=report,
        preparation=dict(preparation),
        usage=ledger.snapshot(),
        reason=reason,
        started_at=started_at,
        finished_at=finished_at,
    )


def _warnings(request: FitRequest, pipeline: FittedPipeline, exhausted: Any) -> tuple[str, ...]:
    """Return the non-fatal observations worth recording on a successful fit.

    Args:
        request: The request that was fitted.
        pipeline: The fitted preprocessing pipeline.
        exhausted: The resource dimension that was exceeded, if any.

    Returns:
        The warnings, in a stable order.
    """
    warnings: list[str] = []
    if exhausted is not None:
        warnings.append(
            f"the fit exceeded the declared {exhausted.value} ceiling; the model was "
            "kept because it had already been fitted, and the usage records the breach"
        )
    if not request.held_out:
        warnings.append(
            "no held-out partition was supplied, so every measurement on this result "
            "is a training measurement"
        )
    if not request.validation_report:
        warnings.append(
            "no Module 018 validation report was supplied; this module does not judge "
            "whether the dataset can be trusted and records that none was provided"
        )
    if request.spec.missing_values is MissingValuePolicy.IMPUTE and not any(
        step.kind.value == "impute" for step in pipeline.steps
    ):
        warnings.append(
            "the missing-value policy is IMPUTE but the transform pipeline holds no "
            "imputer, so feature holes reached the solver"
        )
    return tuple(warnings)


def _parameter_count(parameters: Mapping[str, Any]) -> int:
    """Return how many numbers a fitted model stores.

    Args:
        parameters: The fitted state.

    Returns:
        A count of the scalar values, used to bound the stored artefact. Nested lists
        are counted element-wise, which is what makes a deep tree's count large and a
        linear model's small — the two things a parameter ceiling is meant to
        distinguish.
    """
    total = 0
    for value in parameters.values():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += 1
        elif isinstance(value, (list, tuple)):
            total += sum(
                _parameter_count(item)
                if isinstance(item, dict)
                else (len(item) if isinstance(item, (list, tuple)) else 1)
                for item in value
            )
        elif isinstance(value, dict):
            total += _parameter_count(value)
    return total
