"""Datasets and validation: the substrate every later answer rests on.

Two services, and they are the first pair on purpose. Everything an external
application does with AQRP starts with a dataset, and Module 018's whole reason
for existing is that a study run on an unsound one measures the dataset's defects
rather than the strategy's.

**Neither service chooses anything.** :class:`DatasetService` builds exactly the
:class:`~aqrp.datasets.DatasetSpec` it was handed — no feature selection, no
timeframe search, no split search — because Module 017's boundary forbids those
and an SDK that did them would be routing around it.
:class:`ValidationService` reports what Module 018 found; it does not decide
whether a finding matters, and it never repairs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.datasets import DATASET_ENGINE_VERSION, DatasetBuilder
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.services.base import Service
from aqrp.validation import VALIDATION_ENGINE_VERSION, DatasetValidator

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.datasets import BuildOptions, Dataset, DatasetSource, DatasetSpec
    from aqrp.sdk.results import Response
    from aqrp.validation import ValidationConfig, ValidationReport

__all__ = ["DatasetService", "ValidationService"]


class DatasetService(Service):
    """Build and describe research datasets. Module 017's public face.

    Delegates to :class:`aqrp.datasets.DatasetBuilder` and nothing else. The
    specification is the caller's: this service resolves no universe, selects no
    features and searches no split, because Module 017 is forbidden all three and
    an SDK that did them would be a search nobody recorded.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> service = DatasetService(capabilities=CapabilitySet.discover())
        >>> service.name
        'datasets'
        >>> service.describe()["delegates_to"]
        ['aqrp.datasets']
    """

    NAME: ClassVar[str] = "datasets"
    CAPABILITY: ClassVar[Capability] = Capability.DATASETS
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.datasets",)

    def build(
        self,
        spec: DatasetSpec,
        source: DatasetSource,
        *,
        options: BuildOptions | None = None,
        actions: Mapping[str, Any] | None = None,
        higher: Mapping[tuple[str, str], Any] | None = None,
    ) -> Response[Dataset]:
        """Build the dataset the specification describes.

        Args:
            spec: What to build. Passed through unchanged — rule 10.
            source: Where the bars come from.
            options: Module 017's build options, when the caller has any.
            actions: Corporate-action schedules by symbol.
            higher: Higher-timeframe chunks, keyed by symbol and timeframe.

        Returns:
            The dataset, with provenance carrying **Module 017's own** dataset
            identity rather than one this layer invented.

        Raises:
            SDKCapabilityError: If datasets are not available here.
            SDKValidationError: If the specification is rejected.
            SDKExecutionError: If the build fails.

        Example:
            >>> DatasetService.operations()
            ['build', 'describe_spec']
        """
        builder = DatasetBuilder(spec) if options is None else DatasetBuilder(spec, options)
        return self._delegate(
            "build",
            lambda: builder.build(source, actions=actions, higher=higher),
            arguments={"spec": _fingerprint(spec), "source": type(source).__name__},
            source_version=DATASET_ENGINE_VERSION,
        )

    def describe_spec(self, spec: DatasetSpec) -> Response[dict[str, Any]]:
        """Return what a specification declares, without building anything.

        Useful before a long build: it answers "what did I actually ask for?"
        from the specification's own rendering.

        Args:
            spec: The specification to describe.

        Returns:
            The specification's own mapping, unmodified.

        Raises:
            SDKCapabilityError: If datasets are not available here.
            SDKSerializationError: If the specification cannot be rendered.
        """
        return self._delegate(
            "describe_spec",
            lambda: _render(spec),
            arguments={"spec": _fingerprint(spec)},
            source_version=DATASET_ENGINE_VERSION,
        )


class ValidationService(Service):
    """Judge whether a dataset is sound. Module 018's public face.

    Delegates to :class:`aqrp.validation.DatasetValidator`. It reports findings;
    it does not decide whether a finding matters, does not repair anything, and
    has no opinion about profitability — Module 018's boundary is
    *validation-judges-data-not-profitability*, and this service inherits it
    whole.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> ValidationService(capabilities=CapabilitySet.discover()).name
        'validation'
    """

    NAME: ClassVar[str] = "validation"
    CAPABILITY: ClassVar[Capability] = Capability.VALIDATION
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.validation",)

    def validate(
        self,
        dataset: Dataset,
        *,
        config: ValidationConfig | str | None = None,
    ) -> Response[ValidationReport]:
        """Validate a dataset against a declared rule profile.

        Args:
            dataset: The dataset to judge.
            config: A validation configuration or a profile name. ``None`` uses
                Module 018's own default — which is its choice, not this
                layer's.

        Returns:
            The report, carrying Module 018's own validation identity. **A
            report of failures is a successful call**: the platform ran and
            answered. Only a validator that could not run raises.

        Raises:
            SDKCapabilityError: If validation is not available here.
            SDKExecutionError: If the validator itself fails.
        """
        validator = DatasetValidator(config)
        return self._delegate(
            "validate",
            lambda: validator.validate(dataset),
            arguments={"config": str(config) if config is not None else None},
            source_version=VALIDATION_ENGINE_VERSION,
        )

    def available_rules(
        self, *, config: ValidationConfig | str | None = None
    ) -> Response[tuple[Any, ...]]:
        """Return the rules a configuration selects.

        Args:
            config: A validation configuration or profile name.

        Returns:
            The selected rule specifications, in Module 018's own order.

        Raises:
            SDKCapabilityError: If validation is not available here.
        """
        validator = DatasetValidator(config)
        return self._delegate(
            "available_rules",
            validator.selected_rules,
            arguments={"config": str(config) if config is not None else None},
            source_version=VALIDATION_ENGINE_VERSION,
        )


def _fingerprint(value: object) -> str:
    """Return a stable, short description of a specification for an identity.

    Args:
        value: The specification.

    Returns:
        The object's own identity or fingerprint where it publishes one, and its
        type name otherwise. Deliberately **not** a digest of the whole object:
        the SDK's request identity names the call, and the artefact's identity
        is the module's to derive.
    """
    for attribute in ("identity", "fingerprint", "digest", "spec_id"):
        found = getattr(value, attribute, None)
        if found:
            return str(found)
    return type(value).__name__


def _render(value: object) -> dict[str, Any]:
    """Return an object's own canonical mapping.

    Args:
        value: The object.

    Returns:
        Its ``to_dict`` where it has one, and a minimal type record otherwise.
        The SDK does not construct a representation of a platform object that
        the platform declined to publish.
    """
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        rendered = to_dict()
        return dict(rendered) if isinstance(rendered, dict) else {"value": rendered}
    return {"type": type(value).__name__}
