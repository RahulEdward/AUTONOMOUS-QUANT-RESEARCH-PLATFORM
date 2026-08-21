"""What a fitted model can say about itself, and nothing it cannot.

One function, :func:`explain`, which asks a fitted model for its own account and adds
the caveats that account needs.

**Only model-native, deterministic explanations.** A linear model has coefficients. A
logistic model has coefficients on the log-odds scale. A tree has a structure and an
impurity decrease per feature. A baseline has a constant and the honest observation
that it used no feature at all. Each of those is *already computed* by the fit — reading
it costs nothing and invents nothing.

**No permutation importance, no SHAP, no partial dependence.** Every one of those is a
*second computation* over data, and the data it would run over is the question. Run on
the training partition it measures memorisation; run on the held-out partition it reads
the held-out partition, which is the thing the whole leakage layer exists to prevent.
Deciding which is correct is a research judgement, and this module does not make research
judgements. A caller who wants one computes it themselves, on the partition they chose,
where the choice is visible.

**Nothing here changes the model.** Not by dropping a feature, not by re-fitting on a
subset, not by suggesting either. Reading an importance and acting on it is feature
selection, which is a search over subsets, and a search whose trial count nobody
recorded produces a model whose apparent skill includes the selection.

**Every explanation carries its own caveat.** A linear coefficient is comparable across
features only if the features share a scale, and this module does not know whether they
do. A tree's impurity decrease favours high-cardinality features. Both facts are in the
returned mapping rather than left for a reader to know already, because the readers most
likely to be misled are the ones who will not.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.ml.enums import ModelFamily

if TYPE_CHECKING:
    from aqrp.ml.artifact import ModelArtifact
    from aqrp.ml.protocols import Predictor

__all__ = ["EXPLANATION_NOTE", "explain", "explain_artifact"]

#: The standing note carried on every explanation, so a consumer who reads only the
#: JSON knows what the document does not claim.
EXPLANATION_NOTE: Final[str] = (
    "this describes the model that was fitted; it is not a feature ranking, not a "
    "recommendation to change the model, and nothing in this module acts on it"
)


def explain(predictor: Predictor) -> dict[str, Any]:
    """Return a fitted model's own account of itself.

    Args:
        predictor: The fitted model.

    Returns:
        The model-native explanation, with the family, the standing caveat and the
        family-specific caveat attached. Every value in it was computed during the fit;
        nothing here runs the model again or touches data.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.models.linear import LinearRegression
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> fitted = LinearRegression().fit(
        ...     np.array([[0.0], [1.0], [2.0]]),
        ...     np.array([1.0, 3.0, 5.0]),
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> explanation = explain(fitted)
        >>> round(explanation["coefficients"]["x"], 6)
        2.0
        >>> explanation["is_native"]
        True
    """
    native = predictor.explain()
    return {
        **native,
        "caveat": _caveat(predictor.family),
        "is_native": True,
        "note": EXPLANATION_NOTE,
    }


def explain_artifact(artifact: ModelArtifact) -> dict[str, Any]:
    """Return what a stored model says about itself, without restoring it.

    Reads the recorded parameters directly, so an explanation can be produced from an
    artefact in a directory without a registry, a matrix or a process that knows how to
    rebuild the model.

    Args:
        artifact: The stored model.

    Returns:
        The explanation. For a family whose parameters carry coefficients, those
        coefficients paired with the recorded feature names; for a tree, the recorded
        structure summary; otherwise the parameters as stored.

    Example:
        >>> from aqrp.ml.artifact import ModelArtifact
        >>> from aqrp.ml.enums import ModelFamily, TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> artifact = ModelArtifact(
        ...     fit_id="ft-1",
        ...     model="linear_regression",
        ...     family=ModelFamily.LINEAR,
        ...     task=TaskKind.REGRESSION,
        ...     parameters={"coefficients": [2.0], "intercept": 1.0},
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> explain_artifact(artifact)["coefficients"]
        {'x': 2.0}
    """
    parameters = dict(artifact.parameters)
    explanation: dict[str, Any] = {
        "caveat": _caveat(artifact.family),
        "family": artifact.family.value,
        "is_native": True,
        "note": EXPLANATION_NOTE,
    }
    if artifact.family.has_coefficients and "coefficients" in parameters:
        names = artifact.feature_schema.names
        values = [float(item) for item in parameters["coefficients"]]
        key = "coefficients_log_odds" if artifact.family is ModelFamily.LOGISTIC else "coefficients"
        explanation[key] = dict(zip(names, values, strict=False))
        explanation["intercept"] = float(parameters.get("intercept", 0.0))
    elif artifact.family is ModelFamily.TREE:
        explanation.update(
            {
                "depth": parameters.get("depth", 0),
                "leaf_count": parameters.get("leaf_count", 0),
                "node_count": len(parameters.get("nodes", ())),
            }
        )
    elif artifact.family is ModelFamily.BASELINE:
        explanation.update(
            {
                "constant": parameters.get("constant"),
                "strategy": parameters.get("strategy", ""),
            }
        )
    else:
        explanation["parameters"] = parameters
        explanation["is_native"] = False
    return explanation


def _caveat(family: ModelFamily) -> str:
    """Return the caveat a family's explanation needs.

    Args:
        family: The model family.

    Returns:
        The sentence a reader needs in order not to over-read the numbers. Attached to
        every explanation rather than documented once, because the reader most at risk
        of misreading a coefficient is the one who did not read this module.
    """
    return {
        ModelFamily.LINEAR: (
            "coefficient magnitude is comparable across features only if the features "
            "share a scale; nothing here checks that or standardises for you"
        ),
        ModelFamily.LOGISTIC: (
            "coefficients are on the log-odds scale, not the probability scale; a "
            "coefficient of 0.5 is not a five-percentage-point effect"
        ),
        ModelFamily.TREE: (
            "impurity decrease favours high-cardinality features and is not corrected "
            "for that here; it describes this tree rather than the relationship"
        ),
        ModelFamily.BASELINE: (
            "a baseline uses no feature; it is the control other models are read "
            "against, and this module never performs that comparison"
        ),
        ModelFamily.EXTERNAL: (
            "this model came from an adapter, so nothing here can vouch for what its "
            "explanation means or whether it is deterministic"
        ),
    }[family]
