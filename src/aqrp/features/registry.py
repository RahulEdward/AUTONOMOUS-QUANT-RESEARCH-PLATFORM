"""The feature registry and the custom-feature SDK.

The extension point of the whole module. A feature is a function plus a
description of what it needs and what it produces, and this is where the two are
bound to a name::

    @register_feature(
        "custom.overnight_pressure",
        kind=FeatureKind.GAP,
        summary="Gap size relative to the previous session's range.",
        defaults={"window": 20},
        warmup=lambda spec: int(spec.value("window", 20)),
    )
    def _overnight_pressure(context: FeatureContext, spec: FeatureSpec) -> FeatureOutput:
        gap = context.chunk.open - shift(context.chunk.close, 1)
        return {"": safe_divide(gap, rolling_mean(context.range_, spec.value("window")))}

That is the entire contract. A deployment's own feature is registered the same
way the shipped ones are, appears in the same catalogue, is fingerprinted by the
same rule, participates in the same dependency graph and is trimmed by the same
warm-up accounting - because there is no second path.

**A definition declares its warm-up rather than having it inferred.** Nothing
can work out from a function body that a 14-period average needs 14 bars.
Getting it wrong in the safe direction wastes data; getting it wrong in the
unsafe direction feeds a model rows computed from three observations, which is
invisible. So it is stated, and the pipeline's validation checks the claim
against the ``nan`` prefix the function actually produced.

**A definition declares what it reads.** ``requires`` names the auxiliary
columns - spread, open interest, a reference series - the feature needs, so a
pipeline built against a context that lacks them fails at *construction* with
the missing column named, rather than four minutes into a computation with a
``KeyError``.

**Registration is explicit and collisions are refused.** A plugin that silently
replaced ``volatility.atr`` would change what every study in the process means
by it. ``replace=True`` exists for the deployment that genuinely wants to, and
it has to say so.

**The shipped catalogue is registered on import of** :mod:`aqrp.features`. Until
then the registry is empty, which is what makes it possible to test the registry
itself without two hundred definitions in the way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, ValidationError
from aqrp.features.spec import FeatureKind, FeatureSpec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.features.context import FeatureContext

__all__ = [
    "REGISTRY",
    "FeatureDefinition",
    "FeatureFunction",
    "FeatureOutput",
    "FeatureRegistry",
    "register_feature",
]

type FeatureOutput = dict[str, NDArray[np.float64]]
"""What a feature function returns: output suffix to values.

The empty suffix is the primary output and takes the specification's own name;
any other suffix is appended - a factory returning ``{"": upper, "_lower": lower}``
at spec name ``bands_20`` produces ``bands_20`` and ``bands_20_lower``.
"""

type FeatureFunction = Callable[[FeatureContext, FeatureSpec], FeatureOutput]
"""The signature every feature implements."""

#: The suffix of a factory's primary output.
PRIMARY: Final[str] = ""


@dataclass(frozen=True, slots=True)
class FeatureDefinition:
    """A registered feature: what it computes, needs, and costs.

    Attributes:
        name: The factory name, ``family.feature``.
        kind: Which family it belongs to.
        compute: The function. Takes the context and the specification, returns
            a mapping of output suffix to values.
        summary: One sentence describing what the feature measures. Ends up in
            every column's metadata and in the catalogue listing, so it is the
            documentation a researcher actually reads.
        defaults: Parameter defaults, applied to a specification before the
            function sees it. Declaring them here rather than reading them
            inside the function is what lets the registry list a feature's
            parameters without executing it.
        outputs: Suffixes the function returns, primary first. Declared so a
            dependency graph can resolve a reference to a secondary output
            before anything is computed.
        warmup: How many leading rows the feature cannot fill, as a function of
            the specification.
        requires: Auxiliary context columns the feature reads.
        consumes_inputs: Whether the feature reads other features rather than
            the bars. A specification for one of these with no ``inputs`` is
            refused at construction.
        unbounded_memory: Whether the feature's value at a bar depends on
            *every* earlier bar rather than on a bounded window. True for the
            exponentially smoothed families, whose recursion has no finite
            warm-up. Declared conservatively - if any parameterisation is
            unbounded, so is the definition - because the streaming mode's
            exactness guarantee holds only for the bounded ones, and a feature
            that quietly broke it would make a chunked run disagree with a
            whole-series run by an amount nobody could bound.

    Example:
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> definition = FeatureDefinition(
        ...     name="example.constant",
        ...     kind=FeatureKind.CUSTOM,
        ...     compute=lambda context, spec: {},
        ...     summary="A constant.",
        ...     defaults={"window": 5},
        ... )
        >>> definition.family
        'example'
        >>> definition.resolve(FeatureSpec.of("example.constant")).value("window")
        5
        >>> definition.column_names(FeatureSpec.of("example.constant", window=5))
        ('example_constant_5',)
    """

    name: str
    kind: FeatureKind
    compute: Callable[[FeatureContext, FeatureSpec], FeatureOutput]
    summary: str
    defaults: Mapping[str, Any] = field(default_factory=dict)
    outputs: tuple[str, ...] = (PRIMARY,)
    warmup: Callable[[FeatureSpec], int] | None = None
    requires: tuple[str, ...] = ()
    consumes_inputs: bool = False
    unbounded_memory: bool = False

    def __post_init__(self) -> None:
        """Validate the definition.

        Raises:
            ValidationError: If the name is not ``family.feature``, if the
                summary is empty, or if the outputs do not begin with the
                primary suffix. The summary is required because a catalogue of
                two hundred features with no descriptions is a list of names
                nobody can choose from.
        """
        FeatureSpec(factory=self.name)
        if not self.summary.strip():
            message = "a feature definition needs a one-sentence summary"
            raise ValidationError(message, context={"factory": self.name})
        if not self.outputs or self.outputs[0] != PRIMARY:
            message = "a feature's outputs must begin with the primary (empty) suffix"
            raise ValidationError(
                message, context={"factory": self.name, "outputs": list(self.outputs)}
            )
        if len(set(self.outputs)) != len(self.outputs):
            message = "a feature declares a duplicate output suffix"
            raise ValidationError(
                message, context={"factory": self.name, "outputs": list(self.outputs)}
            )

    @property
    def family(self) -> str:
        """Return the factory's family prefix."""
        return self.name.split(".", 1)[0]

    def resolve(self, spec: FeatureSpec) -> FeatureSpec:
        """Return the specification with this definition's defaults applied.

        Args:
            spec: The caller's specification.

        Returns:
            A specification carrying every parameter, so the function never has
            to supply a default of its own and the fingerprint reflects the
            parameters actually used rather than the ones the caller happened to
            name.

        Raises:
            ValidationError: If the specification names a parameter the
                definition does not declare. Refused rather than ignored: a
                misspelled ``windwo=20`` that silently used the default is a
                study that reports one parameterisation and computed another.
        """
        unknown = {key for key, _ in spec.params} - set(self.defaults)
        if unknown:
            message = "a feature specification names parameters the factory does not declare"
            raise ValidationError(
                message,
                context={
                    "factory": self.name,
                    "unknown": sorted(unknown),
                    "declared": sorted(self.defaults),
                },
            )
        if self.consumes_inputs and not spec.inputs:
            message = "this feature transforms another feature and needs an input"
            raise ValidationError(message, context={"factory": self.name})
        merged = {**dict(self.defaults), **spec.as_dict()}
        return FeatureSpec.of(self.name, inputs=spec.inputs, alias=spec.alias, **merged)

    def warmup_for(self, spec: FeatureSpec) -> int:
        """Return how many leading rows the feature cannot fill.

        Args:
            spec: The resolved specification.

        Returns:
            The warm-up, zero when the definition declares none.

        Raises:
            ValidationError: If the declared warm-up is negative.
        """
        if self.warmup is None:
            return 0
        value = int(self.warmup(spec))
        if value < 0:
            message = "a feature's declared warm-up must not be negative"
            raise ValidationError(message, context={"factory": self.name, "warmup": value})
        return value

    def column_names(self, spec: FeatureSpec) -> tuple[str, ...]:
        """Return the column names a specification will produce.

        Args:
            spec: The specification.

        Returns:
            One name per declared output: the specification's own name for the
            primary, and that name plus the suffix for the rest.
        """
        return tuple(f"{spec.name}{suffix}" for suffix in self.outputs)

    def describe(self) -> dict[str, Any]:
        """Return the definition as a JSON-ready mapping.

        Returns:
            Everything a catalogue listing shows.
        """
        return {
            "factory": self.name,
            "family": self.family,
            "kind": self.kind.value,
            "summary": self.summary,
            "parameters": dict(self.defaults),
            "outputs": list(self.outputs),
            "requires": list(self.requires),
            "consumes_inputs": self.consumes_inputs,
            "unbounded_memory": self.unbounded_memory,
            "leaks": self.kind.is_forward_looking,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parameters = ", ".join(f"{key}={value!r}" for key, value in sorted(self.defaults.items()))
        return f"{self.name}({parameters}) - {self.summary}"


class FeatureRegistry:
    """Name-to-definition lookup for every available feature.

    Args:
        definitions: Definitions to register at construction.

    Example:
        >>> from aqrp.features.spec import FeatureKind
        >>> registry = FeatureRegistry()
        >>> registry.register(
        ...     FeatureDefinition(
        ...         name="example.constant",
        ...         kind=FeatureKind.CUSTOM,
        ...         compute=lambda context, spec: {},
        ...         summary="A constant.",
        ...     )
        ... )
        >>> "example.constant" in registry
        True
        >>> registry.families()
        ('example',)
        >>> len(registry)
        1
    """

    __slots__ = ("_definitions", "_frozen")

    def __init__(self, definitions: Iterable[FeatureDefinition] = ()) -> None:
        """Initialise the registry."""
        self._definitions: dict[str, FeatureDefinition] = {}
        self._frozen = False
        for definition in definitions:
            self.register(definition)

    def __len__(self) -> int:
        """Return how many features are registered."""
        return len(self._definitions)

    def __contains__(self, name: str) -> bool:
        """Return whether a factory name is registered."""
        return name in self._definitions

    def __iter__(self) -> Iterator[FeatureDefinition]:
        """Iterate the definitions in name order."""
        return iter(self.all())

    @property
    def is_frozen(self) -> bool:
        """Return whether the registry refuses further registration."""
        return self._frozen

    def register(self, definition: FeatureDefinition, *, replace: bool = False) -> None:
        """Add a definition.

        Args:
            definition: The definition.
            replace: Whether to overwrite an existing entry of the same name.

        Raises:
            DuplicateRegistrationError: If the name is taken and ``replace`` is
                false. Refused rather than overwritten, because a plugin that
                silently replaced ``volatility.atr`` would change what every
                study in the process means by it.
            ValidationError: If the registry is frozen.
        """
        if self._frozen:
            message = "the feature registry is frozen"
            raise ValidationError(message, context={"factory": definition.name})
        if definition.name in self._definitions and not replace:
            message = "a feature is already registered under this name"
            raise DuplicateRegistrationError(message, context={"factory": definition.name})
        self._definitions[definition.name] = definition

    def unregister(self, name: str) -> FeatureDefinition:
        """Remove a definition.

        Args:
            name: The factory name.

        Returns:
            The definition that was removed, so a caller that is temporarily
            replacing one can put it back.

        Raises:
            NotFoundError: If nothing is registered under the name.
            ValidationError: If the registry is frozen.

        The symmetric half of :meth:`register`. A registry that can only grow
        makes a test that registers one definition leak it into every test that
        follows, and makes an extension - a plugin, or Module 012's indicator
        catalogue - impossible to withdraw once loaded. Freezing is still the
        way a deployment fixes its catalogue; this is the way a caller undoes
        its own registration before that happens.
        """
        if self._frozen:
            message = "the feature registry is frozen"
            raise ValidationError(message, context={"factory": name})
        definition = self.get(name)
        del self._definitions[name]
        return definition

    def get(self, name: str) -> FeatureDefinition:
        """Return one definition.

        Args:
            name: The factory name.

        Returns:
            The definition.

        Raises:
            NotFoundError: If nothing is registered under the name. The error
                names the closest family's members, which is what turns a
                half-remembered name into a one-second fix.
        """
        found = self._definitions.get(name)
        if found is not None:
            return found
        family = name.split(".", 1)[0]
        message = "no feature is registered under this name"
        raise NotFoundError(
            message,
            context={"factory": name, "in_family": list(self.names(family=family))[:20]},
        )

    def names(self, *, family: str = "", kind: FeatureKind | None = None) -> tuple[str, ...]:
        """Return the registered factory names, filtered and sorted.

        Args:
            family: Keep only this family, or every family when empty.
            kind: Keep only this feature kind, or every kind when ``None``.

        Returns:
            The names, sorted.
        """
        return tuple(
            sorted(
                definition.name
                for definition in self._definitions.values()
                if (not family or definition.family == family)
                and (kind is None or definition.kind is kind)
            )
        )

    def families(self) -> tuple[str, ...]:
        """Return every registered family, sorted."""
        return tuple(sorted({definition.family for definition in self._definitions.values()}))

    def all(self) -> tuple[FeatureDefinition, ...]:
        """Return every definition, ordered by name."""
        return tuple(self._definitions[name] for name in sorted(self._definitions))

    def freeze(self) -> None:
        """Refuse further registration.

        Called by the composition root once plugins have loaded, so that the set
        of available features becomes a property of the deployment rather than
        of import order - the same guarantee
        :meth:`aqrp.core.container.Container.seal` makes about bindings.
        """
        self._frozen = True

    def describe(self) -> dict[str, Any]:
        """Return the registry as a JSON-ready mapping.

        Returns:
            The counts by family and every definition.
        """
        counts: dict[str, int] = {}
        for definition in self._definitions.values():
            counts[definition.family] = counts.get(definition.family, 0) + 1
        return {
            "count": len(self._definitions),
            "frozen": self._frozen,
            "families": dict(sorted(counts.items())),
            "features": [definition.describe() for definition in self.all()],
        }


#: The registry the shipped catalogue registers into and the pipeline defaults
#: to. A module-level singleton for the same reason
#: :data:`aqrp.sessions.calendars.CALENDARS` is one: the catalogue is a property
#: of the installed platform, and threading it through every call site would
#: make the common case verbose to no benefit. A pipeline may be given its own.
REGISTRY: Final[FeatureRegistry] = FeatureRegistry()


# The parameter list IS the declaration surface of a feature: each entry is
# something the registry publishes about the feature and something a reader of
# a catalogue listing sees. Grouping them into a settings object to satisfy the
# argument-count rule would hide them from the one place they must appear.
def register_feature(  # noqa: PLR0913
    name: str,
    *,
    kind: FeatureKind,
    summary: str,
    defaults: Mapping[str, Any] | None = None,
    outputs: tuple[str, ...] = (PRIMARY,),
    warmup: Callable[[FeatureSpec], int] | None = None,
    requires: tuple[str, ...] = (),
    consumes_inputs: bool = False,
    unbounded_memory: bool = False,
    registry: FeatureRegistry | None = None,
) -> Callable[
    [Callable[[FeatureContext, FeatureSpec], FeatureOutput]],
    Callable[[FeatureContext, FeatureSpec], FeatureOutput],
]:
    """Register a feature function, as a decorator.

    The custom-feature SDK. A deployment's own feature is written and registered
    exactly as the shipped ones are, and there is no second path - which is what
    guarantees it is fingerprinted, ordered, warmed up, validated and cached the
    same way.

    Args:
        name: The factory name, ``family.feature``.
        kind: Which family it belongs to.
        summary: One sentence describing what it measures.
        defaults: Parameter defaults. A parameter absent from here is refused on
            a specification, so this is also the declaration of what the feature
            accepts.
        outputs: Suffixes the function returns, primary first.
        warmup: How many leading rows the feature cannot fill, as a function of
            the resolved specification.
        requires: Auxiliary context columns the feature reads.
        consumes_inputs: Whether the feature transforms another feature.
        unbounded_memory: Whether the feature depends on every earlier bar
            rather than on a bounded window.
        registry: Where to register; the module singleton when ``None``.

    Returns:
        The decorator, which returns the function unchanged so it stays directly
        callable and directly testable.

    Raises:
        DuplicateRegistrationError: If the name is already taken.
        ValidationError: If the definition is invalid.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.spec import FeatureKind
        >>> registry = FeatureRegistry()
        >>> @register_feature(
        ...     "example.midpoint",
        ...     kind=FeatureKind.PRICE,
        ...     summary="Midpoint of the bar's range.",
        ...     registry=registry,
        ... )
        ... def _midpoint(context, spec):
        ...     return {"": (context.chunk.high + context.chunk.low) / 2.0}
        >>> registry.get("example.midpoint").summary
        "Midpoint of the bar's range."
    """
    target = REGISTRY if registry is None else registry

    def decorate(
        function: Callable[[FeatureContext, FeatureSpec], FeatureOutput],
    ) -> Callable[[FeatureContext, FeatureSpec], FeatureOutput]:
        target.register(
            FeatureDefinition(
                name=name,
                kind=kind,
                compute=function,
                summary=summary,
                defaults=dict(defaults or {}),
                outputs=outputs,
                warmup=warmup,
                requires=requires,
                consumes_inputs=consumes_inputs,
                unbounded_memory=unbounded_memory,
            )
        )
        return function

    return decorate
