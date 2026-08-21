"""Which model, which fit, which artefact — derived from content alone.

Every identifier in this module is a digest of the thing it names. Nothing else goes
in: not the clock, not a random token, not the process, not the machine, not the order
the caller happened to list the features in. Two people fitting the same model on the
same dataset under the same specification derive the same identifiers, and that is the
property the whole layer rests on — without it, "is this the model we published?" is
unanswerable.

**Six registers, each answering a question somebody actually asks.**

``ModelSpecId`` — "which model, configured how?" The family, the task, the
hyperparameters and the declared feature and target names. Two callers who wrote the
same specification share it, whatever order they typed the parameters in. Prefix
``md-``.

``TransformId`` — "which preprocessing?" The ordered pipeline of transform kinds and
their declared parameters. Ordered, because standardising then clipping is not
clipping then standardising. Prefix ``tx-``.

``FeatureSchemaId`` — "which columns, meaning what?" The feature names **in order**,
with the fingerprint Module 017 already computed for each. Order matters here and
nowhere else in this module: a design matrix is positional, and a model fitted against
one column order and used against another produces confident nonsense. Prefix ``fx-``.

``FitId`` — "which fit?" The specification, the transform pipeline, the feature and
target schemas, the dataset identity and version, the split identity, the seed and the
engine version. Everything that decides what the fitted parameters will be, and
nothing that does not. Prefix ``ft-``.

``ArtifactId`` — "which stored model?" The fit identity plus the digest of the fitted
parameters themselves. Distinct from ``FitId`` on purpose: the fit identity can be
computed *before* the solver runs, which is what lets a caller ask whether the work is
already done; the artefact identity can only be computed after, and is what proves the
solver produced what it claims.

``EvaluationId`` — "which measurement?" The artefact, the partition evaluated and the
metric set. Prefix ``ev-``.

**Time is metadata everywhere and identity nowhere.** A fit records when it ran and
how long it took because a reader wants to know. No timestamp and no duration reaches
a digest, so a model fitted twice on two machines on two days has one identity — which
is exactly what "reproducible" has to mean if it is to mean anything.

**A digest never covers a tag or a free-form note.** Those are how a model is *found*,
not what it *is*; folding them in would mean labelling a model created a second model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.ml.errors import ModelSpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ARTIFACT_ID_PREFIX",
    "ARTIFACT_SCHEMA_VERSION",
    "EVALUATION_ID_PREFIX",
    "FEATURE_SCHEMA_ID_PREFIX",
    "FIT_ID_PREFIX",
    "ML_ENGINE_VERSION",
    "MODEL_SPEC_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "TRANSFORM_ID_PREFIX",
    "artifact_identity",
    "canonical_payload",
    "content_digest",
    "evaluation_identity",
    "feature_schema_identity",
    "fit_identity",
    "model_spec_identity",
    "transform_identity",
]

#: The modelling layer's own version. Bumped when a change to this package could alter
#: the parameters an unchanged specification fits on unchanged data — a change to a
#: solver, to how a transform is applied, or to what a digest covers. It is inside
#: every identity, so a model fitted by a different build is never mistaken for one
#: fitted by this. A change that alters only rendering does not bump it.
ML_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every serialised artefact. A reader five years from
#: now knows which shape it is holding, and a load reports a document written under a
#: version this build does not know rather than guessing at it.
ARTIFACT_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every artefact schema version this build can read. A single entry today; the tuple
#: exists so that adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (ARTIFACT_SCHEMA_VERSION,)

#: Prefix on every model-specification identifier.
MODEL_SPEC_ID_PREFIX: Final[str] = "md-"

#: Prefix on every transform-pipeline identifier.
TRANSFORM_ID_PREFIX: Final[str] = "tx-"

#: Prefix on every feature-schema identifier.
FEATURE_SCHEMA_ID_PREFIX: Final[str] = "fx-"

#: Prefix on every fit identifier.
FIT_ID_PREFIX: Final[str] = "ft-"

#: Prefix on every stored-artefact identifier.
ARTIFACT_ID_PREFIX: Final[str] = "ma-"

#: Prefix on every evaluation identifier.
EVALUATION_ID_PREFIX: Final[str] = "ev-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this module fingerprints passes through here first. The check is
    performed by attempting the serialisation and discarding the text: a value JSON
    cannot represent must be refused where it is supplied, because the alternative is
    a fingerprint over a ``repr`` that embeds a memory address and changes every
    process.

    Args:
        value: The candidate payload.
        field: The field's name, for the error message.

    Returns:
        The value, unchanged.

    Raises:
        ModelSpecError: If the value is not canonically serialisable.

    Example:
        >>> canonical_payload({"alpha": 0.1}) == {"alpha": 0.1}
        True
    """
    try:
        canonical_json(value)
    except SerializationError as error:
        message = f"{field} is not canonically serialisable"
        raise ModelSpecError(
            message, context={"field": field, "type": type(value).__name__}, cause=error
        ) from error
    return value


def content_digest(value: Any, *, field: str = "payload") -> str:
    """Return the digest of a canonically serialisable value.

    Args:
        value: The payload.
        field: The field's name, for the error message.

    Returns:
        The lowercase hex digest of the value's canonical JSON form.

    Raises:
        ModelSpecError: If the value is not canonically serialisable.

    Example:
        >>> content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
        True
    """
    return hash_value(canonical_payload(value, field=field))


def model_spec_identity(
    *,
    family: str,
    task: str,
    hyperparameters: Mapping[str, Any],
    features: Sequence[str],
    target: str,
) -> str:
    """Return the identifier of one model specification.

    Args:
        family: The :class:`~aqrp.ml.enums.ModelFamily` value.
        task: The :class:`~aqrp.ml.enums.TaskKind` value.
        hyperparameters: The declared configuration.
        features: The declared feature names.
        target: The declared target name.

    Returns:
        The ``md-`` identifier. Hyperparameters are taken sorted, so two callers who
        typed the same configuration in different orders share it. Feature names are
        taken **in order**, because a design matrix is positional.

    Raises:
        ModelSpecError: If the hyperparameters are not canonically serialisable.

    Example:
        >>> a = model_spec_identity(
        ...     family="linear",
        ...     task="regression",
        ...     hyperparameters={"alpha": 0.1, "fit_intercept": True},
        ...     features=["x1", "x2"],
        ...     target="y",
        ... )
        >>> b = model_spec_identity(
        ...     family="linear",
        ...     task="regression",
        ...     hyperparameters={"fit_intercept": True, "alpha": 0.1},
        ...     features=["x1", "x2"],
        ...     target="y",
        ... )
        >>> a == b
        True
        >>> a.startswith("md-")
        True
    """
    return MODEL_SPEC_ID_PREFIX + hash_value(
        {
            "engine": ML_ENGINE_VERSION,
            "family": family,
            "features": list(features),
            "hyperparameters": dict(
                sorted(canonical_payload(dict(hyperparameters), field="hyperparameters").items())
            ),
            "register": "model-spec",
            "target": target,
            "task": task,
        }
    )


def transform_identity(steps: Sequence[Mapping[str, Any]]) -> str:
    """Return the identifier of one preprocessing pipeline.

    Args:
        steps: Each step's canonical description, in the order it is applied.

    Returns:
        The ``tx-`` identifier. Order-sensitive: standardising then clipping is a
        different pipeline from clipping then standardising, and a digest that treated
        them as equal would let a cache serve one for the other.

    Raises:
        ModelSpecError: If a step is not canonically serialisable.

    Example:
        >>> transform_identity(()) == transform_identity(())
        True
        >>> transform_identity(({"kind": "standardize"},)) != transform_identity(())
        True
    """
    return TRANSFORM_ID_PREFIX + hash_value(
        {
            "engine": ML_ENGINE_VERSION,
            "register": "transform-pipeline",
            "steps": [canonical_payload(dict(step), field="step") for step in steps],
        }
    )


def feature_schema_identity(
    *, names: Sequence[str], fingerprints: Mapping[str, str] | None = None
) -> str:
    """Return the identifier of an ordered feature schema.

    Args:
        names: The feature names, in the order they occupy columns.
        fingerprints: Module 017's per-column fingerprint, by name. Included so that a
            column whose *recipe* changed while its name did not produces a different
            schema — which is the case a name-only digest would miss entirely.

    Returns:
        The ``fx-`` identifier.

    Example:
        >>> feature_schema_identity(names=["a", "b"]) != feature_schema_identity(names=["b", "a"])
        True
    """
    return FEATURE_SCHEMA_ID_PREFIX + hash_value(
        {
            "engine": ML_ENGINE_VERSION,
            "fingerprints": dict(sorted((fingerprints or {}).items())),
            "names": list(names),
            "register": "feature-schema",
        }
    )


def fit_identity(  # noqa: PLR0913 - one argument per input that decides the
    # fitted parameters; grouping them into an object would hide which of them reach
    # the digest, which is the one thing this function exists to make explicit.
    *,
    spec_id: str,
    transform_id: str,
    feature_schema_id: str,
    target: str,
    dataset_id: str = "",
    dataset_version: str = "",
    split_id: str = "",
    seed: int | None = None,
    engine_version: str = ML_ENGINE_VERSION,
) -> str:
    """Return the identifier of one fit, computable before the solver runs.

    Args:
        spec_id: The model specification.
        transform_id: The preprocessing pipeline.
        feature_schema_id: The ordered feature schema.
        target: The target column's name.
        dataset_id: Which dataset, by its Module 017 identity.
        dataset_version: Which build of it. Separate from the identity because a
            rebuild that changed one row changes every parameter downstream and
            changes nothing a reader would otherwise notice.
        split_id: The Module 017 split plan's fingerprint.
        seed: The declared seed, or ``None`` for a deterministic fit that needs none.
        engine_version: This package's version, overridable so a caller can prove the
            version reaches the identity.

    Returns:
        The ``ft-`` identifier. Everything that decides what the fitted parameters will
        be, and nothing that does not — so it can be computed before any work happens,
        which is exactly when a caller wants to ask whether the work is already done.

    Example:
        >>> fit_identity(
        ...     spec_id="md-1", transform_id="tx-1", feature_schema_id="fx-1", target="y"
        ... ).startswith("ft-")
        True
    """
    return FIT_ID_PREFIX + hash_value(
        {
            "dataset": [dataset_id, dataset_version],
            "engine": engine_version,
            "features": feature_schema_id,
            "register": "fit",
            "seed": seed,
            "spec": spec_id,
            "split": split_id,
            "target": target,
            "transform": transform_id,
        }
    )


def artifact_identity(*, fit_id: str, parameter_digest: str) -> str:
    """Return the identifier of one stored, fitted model.

    Args:
        fit_id: What was fitted.
        parameter_digest: The digest of the fitted parameters themselves.

    Returns:
        The ``ma-`` identifier. Distinct from the fit identity because the fit identity
        says what *should* come out and this says what *did*: two artefacts sharing a
        fit identity and differing here mean the solver is not deterministic, and that
        is a fact worth being able to discover.

    Example:
        >>> artifact_identity(fit_id="ft-1", parameter_digest="abc").startswith("ma-")
        True
    """
    return ARTIFACT_ID_PREFIX + hash_value(
        {
            "engine": ML_ENGINE_VERSION,
            "fit": fit_id,
            "parameters": parameter_digest,
            "register": "model-artifact",
        }
    )


def evaluation_identity(*, artifact_id: str, partition: str, metrics: Sequence[str]) -> str:
    """Return the identifier of one measurement of one model.

    Args:
        artifact_id: The fitted model measured.
        partition: Which partition it was measured on.
        metrics: The metric names computed, in any order.

    Returns:
        The ``ev-`` identifier. Metrics are taken sorted, so two callers who asked for
        the same set in different orders share it.

    Example:
        >>> evaluation_identity(
        ...     artifact_id="ma-1", partition="test", metrics=["mae", "mse"]
        ... ) == evaluation_identity(artifact_id="ma-1", partition="test", metrics=["mse", "mae"])
        True
    """
    return EVALUATION_ID_PREFIX + hash_value(
        {
            "artifact": artifact_id,
            "engine": ML_ENGINE_VERSION,
            "metrics": sorted(metrics),
            "partition": partition,
            "register": "evaluation",
        }
    )
