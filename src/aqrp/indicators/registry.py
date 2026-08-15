"""The indicator registry: one lookup, and one registration path.

Every indicator in the platform is reachable from here, including any a
deployment or a plugin adds::

    INDICATORS.list()  # every name, sorted
    INDICATORS.search("moving average")  # by name, summary or formula
    INDICATORS.categories()  # how many in each
    INDICATORS.metadata("macd")  # the machine-readable description
    INDICATORS.validate("macd", {"fast": 30})  # the parameters, without computing
    INDICATORS.bind("macd", fast=8, slow=21)  # the decision a study records

**It wraps Module 011's feature registry rather than paralleling it.**
Registering an indicator registers its computation as a feature under the
reserved ``indicator`` family, so an indicator is ordered by the same dependency
graph, warmed up by the same composition, cached by the same key, validated by
the same checks and composed with features by the same pipeline. A second
registry would have needed a second copy of all five, and the two would have
disagreed the first time one of them was fixed. The reasoning is
`ADR-0015 <../../../docs/adr/0015-indicators-are-bound-features.md>`_.

**A duplicate name is refused unless the replacement is a later version.**
Silently replacing ``rsi`` would change what every study in the process means by
it. ``replace=True`` exists for the deployment that genuinely intends to, and it
must supply a *strictly greater* version - so the change is visible in every
record that carries the version, and cannot be made by a plugin that merely
re-imported.

**Unregistering exists and is symmetric.** A registry that can only grow makes a
test that registers one indicator leak it into every test that follows, and
makes an extension impossible to withdraw. Removing an indicator removes its
feature too; leaving the computation behind would leave a factory nothing can
describe.

**Registration is deterministic.** The order in which indicators are registered
never affects what is registered, what a listing returns, or what a fingerprint
digests - every accessor sorts, and the catalogue is registered on import of
:mod:`aqrp.indicators` so a listing does not depend on what a process has
happened to build.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, ValidationError
from aqrp.features.registry import REGISTRY as FEATURES, FeatureDefinition
from aqrp.indicators.contract import (
    IndicatorCategory,
    IndicatorDefinition,
    StreamingSemantics,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from aqrp.features.context import FeatureContext
    from aqrp.features.registry import FeatureOutput, FeatureRegistry
    from aqrp.features.spec import FeatureSpec
    from aqrp.indicators.contract import BoundIndicator

__all__ = [
    "INDICATORS",
    "IndicatorRegistry",
    "register_indicator",
]

#: The registry publishes a ``list`` accessor, which shadows the builtin inside
#: the class body and makes ``list[str]`` unreadable as an annotation there.
#: Naming the type once at module scope is the alternative to renaming an
#: accessor the contract asks for.
type Lines = list[str]


class IndicatorRegistry:
    """Name-to-definition lookup for every available indicator.

    Args:
        features: The feature registry the computations are registered into.
            Module 011's module-level singleton by default, which is what makes
            an indicator usable in an ordinary
            :class:`~aqrp.features.pipeline.FeaturePipeline` without any wiring.
            A test supplies its own to stay isolated.

    Example:
        >>> from aqrp.indicators import INDICATORS
        >>> "rsi" in INDICATORS
        True
        >>> INDICATORS.exists("nonesuch")
        False
        >>> INDICATORS.get("rsi").category.value
        'momentum'
    """

    __slots__ = ("_definitions", "_features")

    def __init__(self, features: FeatureRegistry | None = None) -> None:
        """Initialise an empty registry."""
        self._definitions: dict[str, IndicatorDefinition] = {}
        self._features: FeatureRegistry = FEATURES if features is None else features

    def __len__(self) -> int:
        """Return how many indicators are registered."""
        return len(self._definitions)

    def __contains__(self, name: object) -> bool:
        """Return whether a name is registered."""
        return isinstance(name, str) and name in self._definitions

    def __iter__(self) -> Iterator[IndicatorDefinition]:
        """Iterate the definitions in name order."""
        return iter(self.all())

    @property
    def features(self) -> FeatureRegistry:
        """Return the feature registry the computations live in.

        Returns:
            The registry a pipeline must be given for these indicators to
            resolve. The default one for the shipped catalogue, which is why
            ``FeaturePipeline.of(("indicator.rsi", {"period": 14}))`` needs no
            argument.
        """
        return self._features

    def register(self, definition: IndicatorDefinition, *, replace: bool = False) -> None:
        """Add an indicator, and register its computation as a feature.

        Args:
            definition: The indicator.
            replace: Whether to supersede an existing indicator of the same
                name. The replacement must carry a strictly greater version.

        Raises:
            DuplicateRegistrationError: If the name is taken and ``replace`` is
                false.
            ValidationError: If ``replace`` is true and the replacement's version
                does not exceed the existing one's. A replacement at the same
                version would leave two different computations describing
                themselves identically, and every record already written would
                become ambiguous rather than merely old.
        """
        existing = self._definitions.get(definition.name)
        if existing is not None and not replace:
            message = "an indicator is already registered under this name"
            raise DuplicateRegistrationError(
                message,
                context={"indicator": definition.name, "version": existing.version},
            )
        if existing is not None and definition.release <= existing.release:
            message = "a replacement indicator must carry a strictly greater version"
            raise ValidationError(
                message,
                context={
                    "indicator": definition.name,
                    "registered": existing.version,
                    "replacement": definition.version,
                },
            )
        self._features.register(_as_feature(definition), replace=replace)
        self._definitions[definition.name] = definition

    def unregister(self, name: str) -> IndicatorDefinition:
        """Remove an indicator and its computation.

        Args:
            name: The indicator name.

        Returns:
            The definition that was removed, so a caller that is temporarily
            replacing one can put it back.

        Raises:
            NotFoundError: If nothing is registered under the name.
            ValidationError: If the feature registry is frozen, in which case
                neither half is removed - a registry holding a computation
                nothing can describe is worse than one holding both.
        """
        definition = self.get(name)
        if self._features.is_frozen:
            message = "the feature registry is frozen, so this indicator cannot be withdrawn"
            raise ValidationError(message, context={"indicator": name})
        self._features.unregister(definition.factory)
        del self._definitions[name]
        return definition

    def get(self, name: str) -> IndicatorDefinition:
        """Return one indicator.

        Args:
            name: The indicator name.

        Returns:
            The definition.

        Raises:
            NotFoundError: If nothing is registered under the name. The error
                carries the closest matches, which turns a half-remembered name
                into a one-second fix.
        """
        found = self._definitions.get(name)
        if found is not None:
            return found
        message = "no indicator is registered under this name"
        raise NotFoundError(
            message,
            context={"indicator": name, "did_you_mean": list(self.search(name)[:5])},
        )

    def exists(self, name: str) -> bool:
        """Return whether an indicator is registered.

        Args:
            name: The indicator name.

        Returns:
            Whether it is present. The non-raising counterpart of :meth:`get`,
            so a caller probing for an optional indicator does not have to catch.
        """
        return name in self._definitions

    def list(self, *, category: IndicatorCategory | None = None) -> tuple[str, ...]:
        """Return the registered indicator names, sorted.

        Args:
            category: Keep only one category, or every category when ``None``.

        Returns:
            The names.
        """
        return tuple(
            sorted(
                definition.name
                for definition in self._definitions.values()
                if category is None or definition.category is category
            )
        )

    def all(self) -> tuple[IndicatorDefinition, ...]:
        """Return every definition, ordered by name."""
        return tuple(self._definitions[name] for name in sorted(self._definitions))

    def search(self, text: str) -> tuple[str, ...]:
        """Return the indicators whose description mentions a phrase.

        Args:
            text: What to look for, matched case-insensitively against the name,
                the summary, the formula, the reference and the output names.

        Returns:
            The matching names, sorted. Empty for an empty query rather than
            everything: a search box that returns the whole catalogue when the
            user has typed nothing is a listing wearing a search's clothes, and
            :meth:`list` is the listing.

        Example:
            >>> from aqrp.indicators import INDICATORS
            >>> "macd" in INDICATORS.search("convergence")
            True
        """
        needle = text.strip().lower()
        if not needle:
            return ()
        return tuple(
            sorted(
                definition.name
                for definition in self._definitions.values()
                if needle
                in " ".join(
                    (
                        definition.name,
                        definition.summary,
                        definition.formula,
                        definition.reference,
                        *definition.output_names(),
                    )
                ).lower()
            )
        )

    def categories(self) -> dict[str, int]:
        """Return how many indicators each category holds.

        Returns:
            Category name to count, in name order, including the categories
            nothing is registered under - an empty category is a fact about the
            catalogue and omitting it makes the listing depend on what happens
            to be installed.
        """
        counts = dict.fromkeys(sorted(category.value for category in IndicatorCategory), 0)
        for definition in self._definitions.values():
            counts[definition.category.value] += 1
        return counts

    def metadata(self, name: str, **parameters: Any) -> dict[str, Any]:
        """Return one indicator's machine-readable description.

        Args:
            name: The indicator name.
            **parameters: A parameterisation to resolve the warm-up and the
                column names against; the published defaults when none is given.

        Returns:
            The metadata mapping.

        Raises:
            NotFoundError: If the indicator is not registered.
            ValidationError: If the parameters are invalid.
        """
        return self.bind(name, **parameters).metadata()

    def validate(self, name: str, parameters: Mapping[str, Any]) -> dict[str, Any]:
        """Check a parameter set without computing anything.

        Args:
            name: The indicator name.
            parameters: The parameters to check.

        Returns:
            The complete, validated parameter set with defaults filled in.

        Raises:
            NotFoundError: If the indicator is not registered.
            ValidationError: If a parameter is undeclared, of the wrong type,
                outside its bounds, or in an incompatible combination.
        """
        return self.get(name).schema.validate(parameters)

    def bind(self, name: str, **parameters: Any) -> BoundIndicator:
        """Bind an indicator to one parameterisation.

        Args:
            name: The indicator name.
            **parameters: The parameters; the published defaults for any omitted.

        Returns:
            The bound indicator.

        Raises:
            NotFoundError: If the indicator is not registered.
            ValidationError: If the parameters are invalid.
        """
        return self.get(name).bind(**parameters)

    def bind_all(self, names: Iterable[str], **parameters: Any) -> tuple[BoundIndicator, ...]:
        """Bind several indicators to the same parameters.

        Args:
            names: The indicator names.
            **parameters: Parameters applied to each. A parameter an indicator
                does not declare is refused rather than ignored, so this is for
                a set that genuinely shares a parameterisation - a sweep over
                ``source``, say - and not a way to pass a bag of settings.

        Returns:
            The bound indicators, in the order given.

        Raises:
            NotFoundError: If an indicator is not registered.
            ValidationError: If the parameters are invalid for one of them.
        """
        return tuple(self.bind(name, **parameters) for name in names)

    def describe(self) -> dict[str, Any]:
        """Return the whole registry as a JSON-ready mapping.

        Returns:
            The counts by category and every definition.
        """
        return {
            "count": len(self._definitions),
            "categories": self.categories(),
            "indicators": [definition.describe() for definition in self.all()],
        }

    def lines(self) -> Lines:
        """Return the registry as human-readable lines.

        Returns:
            A header, then one line per indicator in name order.
        """
        return [
            f"{len(self._definitions)} indicator(s) in {len(self.categories())} categories",
            *[f"  {definition}" for definition in self.all()],
        ]

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"IndicatorRegistry(indicators={len(self._definitions)})"


def _as_feature(definition: IndicatorDefinition) -> FeatureDefinition:
    """Return the Module 011 feature definition that computes an indicator.

    Args:
        definition: The indicator.

    Returns:
        The feature definition, under the reserved ``indicator`` family.

    The adapter, and the whole of the bridge between the two modules. Three
    things are worth reading twice.

    The feature's ``defaults`` are the schema's defaults, which is what makes
    Module 011 refuse a misspelled parameter at plan time as well as at bind
    time. The feature's ``warmup`` is the bound indicator's, which is what makes
    Module 011's graph compose an indicator's warm-up with everything downstream
    of it. And the compute function *binds before it computes*, so a
    specification that reached the pipeline without passing through
    :meth:`~aqrp.indicators.contract.IndicatorDefinition.bind` is still validated
    against the schema - there is no path to a computation with unchecked
    parameters.
    """

    def _bind(spec: FeatureSpec) -> BoundIndicator:
        return definition.bind_values(spec.as_dict(), inputs=spec.inputs, alias=spec.alias)

    def _compute(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
        return _bind(spec).compute(context)

    return FeatureDefinition(
        name=definition.factory,
        kind=definition.kind,
        compute=_compute,
        summary=definition.summary,
        defaults=definition.schema.defaults(),
        outputs=definition.suffixes(),
        warmup=lambda spec: _bind(spec).warmup,
        requires=definition.requires,
        consumes_inputs=False,
        unbounded_memory=definition.streaming is not StreamingSemantics.EXACT,
    )


#: The registry the shipped catalogue registers into and every accessor defaults
#: to. A module-level singleton for the same reason
#: :data:`aqrp.features.registry.REGISTRY` is one: the catalogue is a property of
#: the installed platform, and threading it through every call site would make
#: the common case verbose to no benefit.
INDICATORS: Final[IndicatorRegistry] = IndicatorRegistry()


def register_indicator(
    definition: IndicatorDefinition,
    *,
    registry: IndicatorRegistry | None = None,
    replace: bool = False,
) -> IndicatorDefinition:
    """Register an indicator, and return it.

    The extension point. A deployment's own indicator is declared and registered
    exactly as a shipped one is, and there is no second path - which is what
    guarantees it is validated, warmed up, ordered, cached, composed and swept
    for look-ahead identically.

    Args:
        definition: The indicator.
        registry: Where to register it; the module singleton when ``None``.
        replace: Whether to supersede an existing indicator of the same name,
            which requires a strictly greater version.

    Returns:
        The definition, unchanged, so it can be bound to a name at the call site.

    Raises:
        DuplicateRegistrationError: If the name is taken and ``replace`` is false.
        ValidationError: If a replacement's version does not exceed the existing
            one's.

    Example:
        >>> from aqrp.features.spec import FeatureKind
        >>> from aqrp.indicators import (
        ...     IndicatorCategory,
        ...     IndicatorDefinition,
        ...     IndicatorOutput,
        ...     IndicatorRegistry,
        ...     register_indicator,
        ... )
        >>> from aqrp.features.registry import FeatureRegistry
        >>> from aqrp.indicators.parameters import ParameterSchema
        >>> registry = IndicatorRegistry(features=FeatureRegistry())
        >>> definition = register_indicator(
        ...     IndicatorDefinition(
        ...         name="midpoint",
        ...         version="1.0.0",
        ...         category=IndicatorCategory.PRICE,
        ...         kind=FeatureKind.PRICE,
        ...         summary="Average of the bar's high and low.",
        ...         schema=ParameterSchema(),
        ...         outputs=(IndicatorOutput("midpoint", "The midpoint.", warmup=lambda bound: 0),),
        ...         compute=lambda context, bound: {
        ...             "": (context.chunk.high + context.chunk.low) / 2.0
        ...         },
        ...         formula="(high + low) / 2",
        ...         reference="Ordinary arithmetic.",
        ...     ),
        ...     registry=registry,
        ... )
        >>> registry.list()
        ('midpoint',)
        >>> definition.factory
        'indicator.midpoint'
    """
    target = INDICATORS if registry is None else registry
    target.register(definition, replace=replace)
    return definition
