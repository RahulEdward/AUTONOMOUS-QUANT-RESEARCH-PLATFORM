"""Which factory builds which named model.

A model specification is a **document**: a family name and a mapping of
hyperparameters. It has to survive being written to disk, committed, read back in
another process a year later and compared with another specification — and a Python
class object survives none of those. So a specification names a factory, and this
register maps the name to it.

**Registration is explicit and a name is claimed once.** Registering a second factory
under a name already taken is refused rather than silently overwriting, because the
failure mode of overwriting is a stored artefact that no longer rebuilds the model it
describes, with nothing anywhere recording the substitution.

**A factory receives a fully specified mapping.** Never a range, never a list of
candidates, never a grid. Expanding one is a search over configurations, and a factory
that accepted a range would be the shortest route to a hidden one — which is why
:func:`build_model` refuses a hyperparameter whose value is a list or a mapping that
looks like a domain, and names the module that does searching instead.

**The register discovers nothing.** No namespace scan, no entry points, no
import-by-convention. :func:`default_registry` registers the six built-in
configurations line by line, and a caller adds theirs by calling
:meth:`ModelRegistry.register`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.ml.enums import TaskKind
from aqrp.ml.errors import ForbiddenCapabilityError, ModelSpecError
from aqrp.ml.models.baseline import BaselineModel
from aqrp.ml.models.linear import LassoRegression, LinearRegression, RidgeRegression
from aqrp.ml.models.logistic import LogisticRegression
from aqrp.ml.models.tree import DecisionTree

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from aqrp.ml.protocols import FittableModel

__all__ = ["BUILTIN_MODELS", "ModelRegistry", "build_model", "default_registry"]

#: Keys whose presence in a hyperparameter mapping means the caller handed a *space*
#: rather than a *value*. A specification carrying one of these is asking this module
#: to expand it, which is generating configurations — a search, and Module 021's job.
#:
#: Deliberately blunt, and the docstring on :func:`build_model` says what the false
#: positives cost: renaming a hyperparameter. A false negative costs a hidden search.
DOMAIN_KEYS: Final[frozenset[str]] = frozenset(
    {"candidates", "choices", "distribution", "grid", "high", "low", "range", "space", "values"}
)

#: The built-in configurations, by the name a specification uses. Six entries across
#: four families; see this package's docstring for why it is short on purpose.
BUILTIN_MODELS: Final[tuple[str, ...]] = (
    "baseline",
    "lasso_regression",
    "linear_regression",
    "logistic_regression",
    "ridge_regression",
    "decision_tree",
)


class ModelRegistry:
    """Which factory builds which named model configuration.

    Example:
        >>> registry = default_registry()
        >>> sorted(registry.names()) == sorted(BUILTIN_MODELS)
        True
        >>> model = registry.build("ridge_regression", {"alpha": 0.5})
        >>> model.family.value, model.hyperparameters()["alpha"]
        ('linear', 0.5)
    """

    __slots__ = ("_factories",)

    def __init__(self, factories: Mapping[str, Callable[..., FittableModel]] | None = None) -> None:
        """Build a registry.

        Args:
            factories: Initial factories, by name.

        Raises:
            ModelSpecError: If a name is blank or a factory is not callable.
        """
        self._factories: dict[str, Callable[..., FittableModel]] = {}
        for name, factory in (factories or {}).items():
            self.register(name, factory)

    def register(
        self,
        name: str,
        factory: Callable[..., FittableModel],
        *,
        replace: bool = False,
    ) -> None:
        """Claim one model name.

        Args:
            name: The name a specification will use.
            factory: A callable taking the hyperparameters as keyword arguments and
                returning a model configuration.
            replace: Whether to replace an existing registration. Visible at the call
                site on purpose: a silent overwrite means a stored artefact no longer
                rebuilds the model it describes.

        Raises:
            ModelSpecError: If the name is blank, the factory is not callable, or the
                name is taken and ``replace`` is not set.
        """
        if not name.strip():
            message = "a model must have a name"
            raise ModelSpecError(message, context={"field": "name"})
        # Widened to ``object`` on purpose: the annotation says "callable", and nothing
        # checks a caller's annotation at runtime. The check below is unreachable to a
        # type checker and entirely reachable to anyone who registers a string.
        candidate: object = factory
        if not callable(candidate):
            message = "a model factory must be callable"
            raise ModelSpecError(message, context={"name": name, "type": type(candidate).__name__})
        if name in self._factories and not replace:
            message = "a model name is claimed once; pass replace=True to override"
            raise ModelSpecError(message, context={"name": name})
        self._factories[name] = factory

    def build(self, name: str, hyperparameters: Mapping[str, Any] | None = None) -> FittableModel:
        """Build one model configuration.

        Args:
            name: The registered name.
            hyperparameters: The fully specified configuration.

        Returns:
            The model.

        Raises:
            ModelSpecError: If the name is unregistered or the factory rejects the
                configuration.
            ForbiddenCapabilityError: If a hyperparameter names a *space* rather than a
                value.
        """
        return build_model(self, name, hyperparameters or {})

    def knows(self, name: str) -> bool:
        """Return whether a model name is registered."""
        return name in self._factories

    def factory(self, name: str) -> Callable[..., FittableModel]:
        """Return the factory for one name.

        Args:
            name: The registered name.

        Returns:
            The factory.

        Raises:
            ModelSpecError: If nothing is registered under the name.
        """
        try:
            return self._factories[name]
        except KeyError as error:
            message = "no model is registered under that name"
            raise ModelSpecError(
                message, context={"name": name, "known": sorted(self._factories)}, cause=error
            ) from error

    def names(self) -> tuple[str, ...]:
        """Return every registered name, sorted."""
        return tuple(sorted(self._factories))

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The registered names and how many there are. The factories are named and
            never rendered.
        """
        return {"count": len(self._factories), "names": list(self.names())}

    def __contains__(self, name: object) -> bool:
        """Return whether a model name is registered."""
        return name in self._factories

    def __iter__(self) -> Iterator[str]:
        """Iterate the registered names, sorted."""
        return iter(self.names())

    def __len__(self) -> int:
        """Return how many models are registered."""
        return len(self._factories)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ModelRegistry({list(self.names())!r})"


def build_model(
    registry: ModelRegistry, name: str, hyperparameters: Mapping[str, Any]
) -> FittableModel:
    """Build one model, refusing a configuration that describes a space.

    Args:
        registry: Where the factory lives.
        name: The registered name.
        hyperparameters: The fully specified configuration.

    Returns:
        The model.

    Raises:
        ModelSpecError: If the name is unregistered, or the factory rejects the
            configuration.
        ForbiddenCapabilityError: If a hyperparameter's value is a list, or its name is
            one of :data:`DOMAIN_KEYS`. Both mean the caller handed a *space* — several
            values to try — and expanding one is generating configurations, which is a
            search. The message names the module that does searching and records every
            candidate it reaches.

    Example:
        >>> registry = default_registry()
        >>> build_model(registry, "baseline", {"task": "regression"}).family.value
        'baseline'
        >>> build_model(registry, "ridge_regression", {"alpha": [0.1, 1.0]})
        Traceback (most recent call last):
        ...
        aqrp.ml.errors.ForbiddenCapabilityError: a hyperparameter names several values...
    """
    _refuse_domain(name, hyperparameters)
    factory = registry.factory(name)
    try:
        return factory(**dict(hyperparameters))
    except TypeError as error:
        message = "the model factory does not accept that hyperparameter set"
        raise ModelSpecError(
            message,
            context={
                "name": name,
                "hyperparameters": sorted(hyperparameters),
                "detail": str(error),
            },
            cause=error,
        ) from error


def _refuse_domain(name: str, hyperparameters: Mapping[str, Any]) -> None:
    """Refuse a hyperparameter mapping that describes a space.

    Args:
        name: The model name, for the message.
        hyperparameters: The candidate configuration.

    Raises:
        ForbiddenCapabilityError: If any value is a list or tuple of candidates, or any
            key is one of :data:`DOMAIN_KEYS`.
    """
    offending = sorted(key for key in hyperparameters if key.lower() in DOMAIN_KEYS)
    multiple = sorted(
        key
        for key, value in hyperparameters.items()
        if isinstance(value, (list, tuple)) and len(value) > 1
    )
    if not offending and not multiple:
        return
    message = (
        "a hyperparameter names several values or a domain rather than one value; "
        "expanding it would be generating configurations, which is a search - that "
        "belongs to aqrp.optimization (Module 021), which records every candidate it "
        "reaches"
    )
    raise ForbiddenCapabilityError(
        message,
        context={
            "model": name,
            "domain_keys": offending,
            "multi_valued": multiple,
            "capability": "generating or expanding a hyperparameter space",
        },
    )


def default_registry() -> ModelRegistry:
    """Return a registry holding the six built-in configurations.

    Explicit rather than automatic: nothing is discovered, and a caller who wants their
    own model adds it with :meth:`ModelRegistry.register`.

    Returns:
        A new registry.

    Example:
        >>> len(default_registry())
        6
    """
    return ModelRegistry(
        {
            "baseline": _baseline,
            "decision_tree": _decision_tree,
            "lasso_regression": LassoRegression,
            "linear_regression": LinearRegression,
            "logistic_regression": LogisticRegression,
            "ridge_regression": RidgeRegression,
        }
    )


def _baseline(*, task: str = TaskKind.REGRESSION.value, **rest: Any) -> BaselineModel:
    """Build a baseline from a document, resolving the task name to its member.

    Args:
        task: The :class:`~aqrp.ml.enums.TaskKind` value.
        **rest: The baseline's own hyperparameters.

    Returns:
        The model.

    Raises:
        ModelSpecError: If the task name is not one of the members.
    """
    return BaselineModel(task=_task(task), **rest)


def _decision_tree(*, task: str = TaskKind.REGRESSION.value, **rest: Any) -> DecisionTree:
    """Build a decision tree from a document, resolving the task name to its member.

    Args:
        task: The :class:`~aqrp.ml.enums.TaskKind` value.
        **rest: The tree's own hyperparameters.

    Returns:
        The model.

    Raises:
        ModelSpecError: If the task name is not one of the members.
    """
    return DecisionTree(task=_task(task), **rest)


def _task(value: str | TaskKind) -> TaskKind:
    """Resolve a task name to its enumeration member.

    Args:
        value: The name or the member.

    Returns:
        The member.

    Raises:
        ModelSpecError: If the name is not one of the members.
    """
    if isinstance(value, TaskKind):
        return value
    try:
        return TaskKind(value)
    except ValueError as error:
        message = "unknown task kind"
        raise ModelSpecError(
            message,
            context={"task": str(value), "known": [item.value for item in TaskKind]},
            cause=error,
        ) from error
