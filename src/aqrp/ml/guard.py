"""The boundary, enforced by a machine rather than promised by a docstring.

Module 024 provides ML infrastructure; it does not do research. Every other file in
this package is written to honour that. This one checks it, at three moments, and
raises :class:`~aqrp.ml.errors.ForbiddenCapabilityError` when it does not hold.

**At specification time.** :func:`check_spec` refuses a specification that asks this
layer to search: a hyperparameter naming several values or a domain, a model name that
claims a tuning capability, a feature list that is a pattern rather than a list.

**At evaluation time.** :func:`check_no_selection` refuses to be handed several results
and asked which is best. There is no function anywhere in this package that takes a
collection of models or a collection of evaluations, and this is what makes that a
checked property rather than an accident of what has been written so far.

**On the package itself, on demand.** :func:`verify_no_search_surface` walks
``aqrp.ml``'s public surface — every exported name and every public method of every
exported class — and refuses any name matching a forbidden fragment. It fails if
somebody adds ``tune_hyperparameters`` to this package in two years. A guard that has
never been observed to fail is not known to be a guard, so it is written to be run.

**What is forbidden, and why each one.**

*Hyperparameter search of any kind.* Grid, random, Bayesian, evolutionary, successive
halving. Each proposes the next configuration from what the last one scored, each
multiplies the number of models fitted, and none of them is honest unless the trial
count is recorded — which is Module 021's whole discipline and none of this module's.

*Model selection.* Choosing between two fitted models on a metric. The moment this
layer can do that, the number it selects on becomes an objective, and a model chosen on
an objective nobody recorded is a model whose apparent skill includes the selection.

*Feature selection that changes the model.* Reading a coefficient or an importance and
dropping a column because of it is a search over subsets. Coefficients and importances
are *reported*; nothing here acts on them.

*Reading a trading result.* No P&L, no Sharpe, no drawdown, no equity curve. A model
metric that could see a trading outcome is a model fitted to one, and the architecture
contract forbids the import as well as this list forbidding the capability.

*Deciding a threshold from a metric.* A classification threshold is a declared
hyperparameter. Choosing it by what it does to F1 is a one-dimensional search.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.ml.errors import ForbiddenCapabilityError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from aqrp.ml.spec import ModelSpec

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "SEARCH_MODULE",
    "check_no_selection",
    "check_spec",
    "verify_no_search_surface",
]

#: The module that is allowed to search over model configurations, and the only one
#: this layer may hand one to. Named as a constant so the refusal can point somewhere.
SEARCH_MODULE: Final[str] = "aqrp.optimization (Module 021)"

#: Every capability this module refuses to perform, as an operator sees them. The
#: machine-readable form of the module's boundary; each entry is quoted back in the
#: error when something asks for it.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "grid, random, Bayesian or evolutionary hyperparameter search",
    "automated hyperparameter tuning of any kind",
    "generating or expanding a configuration space",
    "selecting a best model",
    "ranking or scoring models against each other",
    "feature selection that changes the fitted model",
    "reading a trading result to choose a model",
    "deciding a decision threshold from a metric",
    "generating a trading strategy or rule",
    "generating trading parameter combinations",
    "running an autonomous experiment loop",
    "modifying a research plan",
)

#: Name fragments that claim a forbidden capability. Checked against this package's own
#: public surface by :func:`verify_no_search_surface`, and against a specification's
#: model name by :func:`check_spec`.
#:
#: Deliberately blunt. A fragment list produces false positives — a function honestly
#: named ``describe_ranking_supplied_by_caller`` would trip it — and that is the right
#: trade: a false positive costs a rename, a false negative costs a hidden search.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "auto_ml",
    "automl",
    "bayes_opt",
    "bayesian",
    "best_model",
    "choose_model",
    "evolve",
    "grid_search",
    "halving",
    "hyperband",
    "hyperopt",
    "optimise_",
    "optimize_",
    "pick_best",
    "random_search",
    "rank_models",
    "select_best",
    "select_features",
    "sharpe",
    "tune",
)

#: Keys whose presence in a hyperparameter mapping means a *space* was handed over
#: rather than a *value*. Mirrors
#: :data:`~aqrp.ml.models.registry.DOMAIN_KEYS`, checked here as well so that a
#: specification is refused before it ever reaches a factory.
DOMAIN_KEYS: Final[frozenset[str]] = frozenset(
    {"candidates", "choices", "distribution", "grid", "high", "low", "range", "space", "values"}
)


def check_spec(spec: ModelSpec) -> None:
    """Refuse a specification that asks this layer to search.

    Args:
        spec: The specification.

    Raises:
        ForbiddenCapabilityError: If the model name claims a tuning capability, or a
            hyperparameter names several values or a domain.

    Example:
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> from aqrp.ml.spec import ModelSpec
        >>> spec = ModelSpec(
        ...     model="ridge_regression",
        ...     hyperparameters={"alpha": 0.5},
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> check_spec(spec)
        >>> check_spec(
        ...     ModelSpec(
        ...         model="ridge_regression",
        ...         hyperparameters={"alpha": {"low": 0.1, "high": 1.0}},
        ...         feature_schema=FeatureSchema(names=("x",)),
        ...         target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ...     )
        ... )
        Traceback (most recent call last):
        ...
        aqrp.ml.errors.ForbiddenCapabilityError: a hyperparameter describes a space...
    """
    lowered = spec.model.lower()
    for fragment in FORBIDDEN_NAME_FRAGMENTS:
        if fragment in lowered:
            message = (
                "a model name claims a capability this module does not have; searching "
                f"over configurations belongs to {SEARCH_MODULE}"
            )
            raise ForbiddenCapabilityError(
                message,
                context={
                    "model": spec.model,
                    "fragment": fragment,
                    "forbidden": list(FORBIDDEN_CAPABILITIES),
                },
            )
    _check_no_domain(spec.model, spec.hyperparameters)


def _check_no_domain(model: str, hyperparameters: Mapping[str, Any]) -> None:
    """Refuse a hyperparameter mapping that describes a space.

    Args:
        model: The model name, for the message.
        hyperparameters: The candidate configuration.

    Raises:
        ForbiddenCapabilityError: If a value is a multi-element sequence or a mapping
            holding a domain key, or a key is itself a domain key.
    """
    offending: list[str] = []
    for key, value in hyperparameters.items():
        if key.lower() in DOMAIN_KEYS:
            offending.append(key)
        if isinstance(value, (list, tuple)) and len(value) > 1:
            offending.append(f"{key} (a list of {len(value)} values)")
        if isinstance(value, dict) and set(map(str.lower, value)) & DOMAIN_KEYS:
            offending.append(f"{key} (a domain)")
    if offending:
        message = (
            "a hyperparameter describes a space rather than a value; expanding it "
            f"would be generating configurations, which is a search - that belongs to "
            f"{SEARCH_MODULE}, which records every candidate it reaches"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "model": model,
                "hyperparameters": sorted(offending),
                "capability": "generating or expanding a configuration space",
            },
        )


def check_no_selection(results: Sequence[Any], *, operation: str) -> None:
    """Refuse an operation that would choose between several results.

    Called wherever a plural collection could tempt somebody into a comparison. It
    permits a single result and refuses more than one, which is a blunt rule with a
    precise purpose: it makes "this module never selects" a property somebody has to
    delete code to violate, rather than a property that holds until the first
    convenience helper.

    Args:
        results: The collection.
        operation: What was being attempted, for the message.

    Raises:
        ForbiddenCapabilityError: If more than one result was supplied.

    Example:
        >>> check_no_selection([object()], operation="describe")
        >>> check_no_selection([object(), object()], operation="describe")
        Traceback (most recent call last):
        ...
        aqrp.ml.errors.ForbiddenCapabilityError: this module measures one model at a time...
    """
    if len(results) > 1:
        message = (
            "this module measures one model at a time and never chooses between "
            f"several; ranking or selecting belongs to {SEARCH_MODULE}, which records "
            "how many candidates it considered"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "operation": operation,
                "supplied": len(results),
                "capability": "selecting a best model",
            },
        )


def verify_no_search_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a callable that claims to search.

    Walks :mod:`aqrp.ml`'s public surface and checks every exported name — and every
    public method of every exported class — against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which is
            what a caller wants; supplied explicitly by a test proving the check can
            fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually looked
        at something. A guard that silently inspected nothing would pass forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden capability.

    Example:
        >>> inspected = verify_no_search_surface()
        >>> len(inspected) > 40
        True
        >>> verify_no_search_surface(["tune_hyperparameters"])
        Traceback (most recent call last):
        ...
        aqrp.ml.errors.ForbiddenCapabilityError: this package exports a name that claims...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exports a name that claims a capability Module 024 "
                    f"does not have; searching and selecting belong to {SEARCH_MODULE}"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, methods included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its public
        methods too, because a forbidden capability is at least as likely to arrive as
        ``EvaluationResult.rank_models`` as it is as a bare function.

    Note:
        The package is resolved through :mod:`importlib` rather than imported
        statically. This is self-inspection — the package reading its own surface — and
        a static ``import aqrp.ml`` here would make ``guard`` depend on the ``__init__``
        that imports ``guard``, which is a real cycle rather than an apparent one.
    """
    if names is not None:
        return set(names)
    package = importlib.import_module("aqrp.ml")
    found: set[str] = set()
    for name in getattr(package, "__all__", ()):
        found.add(name)
        value = getattr(package, name, None)
        if inspect.isclass(value):
            found.update(
                f"{name}.{member}"
                for member, _ in inspect.getmembers(value)
                if not member.startswith("_")
            )
    return found
