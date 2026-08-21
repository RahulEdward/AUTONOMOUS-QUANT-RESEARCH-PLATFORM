"""The model catalogue: a small, reliable set, and the register that names them.

Six configurations across four families — baseline, linear (OLS, ridge, lasso),
logistic and tree. That is the whole catalogue, and its size is a decision rather than
a stopping point.

**Why it is small.** A catalogue's value is not its length. Every model here is
implemented in numpy, is deterministic by construction, has a stated tie-break wherever
one is needed, serialises to JSON, and can be read by somebody deciding whether to
trust a result. A hundred algorithms reached through a dependency nobody on the team
can audit would make the catalogue longer and the platform less trustworthy. The
platform's dependency policy asks for a written justification for every direct
dependency, and "so the model count is higher" is not one.

**How to add one anyway.** A caller with an algorithm this does not cover — a gradient
booster, a neural network, something in-house — implements
:class:`~aqrp.ml.protocols.FittableModel`, registers a factory by name, and everything
downstream treats it identically: same identity register, same leakage checks, same
artefact, same evaluation. What it does *not* get is a claim about determinism it has
not earned; an adapter reports :class:`~aqrp.ml.enums.DeterminismLevel.UNKNOWN` unless
its author asserts otherwise, and the artefact records that honestly.

**The registry maps names to factories, not to instances.** A model specification is a
document — a name and a mapping of hyperparameters — so it survives being written to
disk and read back in another process. A factory turns that document into an object.
Nothing here holds a fitted model.
"""

from __future__ import annotations

from aqrp.ml.models.base import add_intercept, check_matrix, finite_or_refuse, require_rows
from aqrp.ml.models.baseline import STRATEGIES, BaselineModel, FittedBaseline
from aqrp.ml.models.linear import (
    DEFAULT_MAX_ITERATIONS,
    DEFAULT_TOLERANCE,
    FittedLinear,
    LassoRegression,
    LinearRegression,
    RidgeRegression,
)
from aqrp.ml.models.logistic import FittedLogistic, LogisticRegression
from aqrp.ml.models.registry import (
    BUILTIN_MODELS,
    ModelRegistry,
    build_model,
    default_registry,
)
from aqrp.ml.models.tree import (
    DEFAULT_MAX_DEPTH,
    DecisionTree,
    FittedTree,
    TreeNode,
)

__all__ = [
    "BUILTIN_MODELS",
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_TOLERANCE",
    "STRATEGIES",
    "BaselineModel",
    "DecisionTree",
    "FittedBaseline",
    "FittedLinear",
    "FittedLogistic",
    "FittedTree",
    "LassoRegression",
    "LinearRegression",
    "LogisticRegression",
    "ModelRegistry",
    "RidgeRegression",
    "TreeNode",
    "add_intercept",
    "build_model",
    "check_matrix",
    "default_registry",
    "finite_or_refuse",
    "require_rows",
]
