"""The complete, immutable statement of one model to be fitted.

A :class:`ModelSpec` is a document. It names a registered model, states every
hyperparameter, names the feature columns in order, names the target and its task, and
carries the transform pipeline and the seed. It can be written by hand, built in
Python, serialised to canonical JSON, read back a year later and compared with another
specification by comparing two identifiers.

**Everything that decides the fitted parameters is in here, and nothing else is.**
That is what makes :attr:`ModelSpec.spec_id` worth having: two specifications with the
same identifier fit the same model, and two with different identifiers do not. A
hyperparameter that lived somewhere else — a module-level default, an environment
variable, a value the pipeline filled in — would be a configuration change no
identifier could notice.

**There is no default hyperparameter set.** A specification carries what the caller
wrote. The *model* has defaults, because a dataclass field has to have one, and those
defaults are resolved into the specification's recorded hyperparameters at build time —
so what is recorded is what was used, not what was typed.

**A specification cannot describe a space.** Not a range, not a list of candidates, not
a grid. :func:`~aqrp.ml.models.registry.build_model` refuses one, and so does
:mod:`aqrp.ml.guard`. Expanding a space is generating configurations, which is a
search, and a search belongs to the module that records how many candidates it reached.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.ml.enums import MissingValuePolicy
from aqrp.ml.errors import ModelSpecError
from aqrp.ml.identity import canonical_payload, model_spec_identity
from aqrp.ml.schema import FeatureSchema, TargetSchema
from aqrp.ml.transforms import TransformPipeline

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.ml.models.registry import ModelRegistry
    from aqrp.ml.protocols import FittableModel

__all__ = ["ModelSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelSpec:
    """One model, configured in full, ready to be fitted.

    Attributes:
        model: The registered model name.
        hyperparameters: The fully specified configuration. Recorded exactly as
            resolved, so what the identity covers is what was used.
        feature_schema: The ordered feature columns.
        target_schema: The target and its task.
        transforms: The preprocessing pipeline. Fitted on the training partition alone,
            always.
        missing_values: What to do about holes.
        seed: The declared seed, for a model that draws random numbers. ``None`` is
            correct for every model in this package's catalogue, all of which are
            deterministic — and is refused for a model that reports itself as needing
            one.
        notes: Free-form prose. Outside the identity: annotating a specification must
            not create a second one.

    Raises:
        ModelSpecError: If the model name is blank, the hyperparameters are not
            canonically serialisable, or the seed is negative.

    Example:
        >>> from aqrp.ml.enums import TaskKind
        >>> spec = ModelSpec(
        ...     model="ridge_regression",
        ...     hyperparameters={"alpha": 0.5},
        ...     feature_schema=FeatureSchema(names=("x1", "x2")),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> spec.spec_id.startswith("md-")
        True
        >>> spec.annotated("reviewed").spec_id == spec.spec_id
        True
    """

    model: str
    hyperparameters: Mapping[str, Any] = field(default_factory=dict)
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    transforms: TransformPipeline = field(default_factory=TransformPipeline)
    missing_values: MissingValuePolicy = MissingValuePolicy.REFUSE
    seed: int | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the specification where it is written.

        Raises:
            ModelSpecError: If the model name is blank, the hyperparameters are not
                canonically serialisable, or the seed is negative.
        """
        if not self.model.strip():
            message = "a model specification must name a registered model"
            raise ModelSpecError(message, context={"field": "model"})
        canonical_payload(dict(self.hyperparameters), field="hyperparameters")
        if self.seed is not None and self.seed < 0:
            message = "a seed cannot be negative"
            raise ModelSpecError(message, context={"field": "seed", "value": self.seed})

    @property
    def spec_id(self) -> str:
        """Return the specification's identity.

        Returns:
            The ``md-`` identifier, over the model name, the task, the hyperparameters,
            the ordered feature names and the target name. Hyperparameters are taken
            sorted, so two callers who typed them in different orders share it.

            The transform pipeline is **not** in here — it has its own identity, and
            the fit identity covers both. Keeping them apart means "same model,
            different preprocessing" is visible as such rather than as two unrelated
            identifiers.
        """
        return model_spec_identity(
            family=self.model,
            task=self.target_schema.task.value,
            hyperparameters=self.hyperparameters,
            features=self.feature_schema.names,
            target=self.target_schema.name,
        )

    @property
    def transform_id(self) -> str:
        """Return the preprocessing pipeline's identity."""
        return self.transforms.transform_id

    def build(self, registry: ModelRegistry) -> FittableModel:
        """Build the model configuration this specification names.

        Args:
            registry: Where the factory lives.

        Returns:
            The model configuration, not yet fitted.

        Raises:
            ModelSpecError: If the model is unregistered, or the factory rejects the
                hyperparameters.
            ForbiddenCapabilityError: If a hyperparameter names a space.
        """
        return registry.build(self.model, self.hyperparameters)

    def resolved(self, registry: ModelRegistry) -> ModelSpec:
        """Return a copy whose hyperparameters are the ones the model actually used.

        A model's dataclass fields have defaults; a caller who names only ``alpha``
        gets the rest from those. This asks the built model what it is configured with
        and records the answer, so the identity covers **what was used** rather than
        what was typed. Every specification the pipeline fits is resolved first.

        Args:
            registry: Where the factory lives.

        Returns:
            A new specification with the full hyperparameter set. Its identity
            generally differs from this one's — deliberately: a specification naming
            three of five hyperparameters is a different, less complete document from
            one naming all five, and the two should not share an identifier.

        Raises:
            ModelSpecError: If the model cannot be built.
        """
        model = self.build(registry)
        return self._replace(hyperparameters=model.hyperparameters())

    def annotated(self, *notes: str) -> ModelSpec:
        """Return a copy carrying additional prose.

        Args:
            *notes: The notes.

        Returns:
            A new specification with the same identity: notes are outside every digest,
            so annotating a specification does not create a second one.
        """
        merged = [*self.notes, *(note for note in notes if note not in self.notes)]
        return self._replace(notes=tuple(merged))

    def _replace(self, **changes: Any) -> ModelSpec:
        """Return a copy with some fields changed.

        Args:
            **changes: The fields to change.

        Returns:
            The new specification.
        """
        current: dict[str, Any] = {
            "feature_schema": self.feature_schema,
            "hyperparameters": self.hyperparameters,
            "missing_values": self.missing_values,
            "model": self.model,
            "notes": self.notes,
            "seed": self.seed,
            "target_schema": self.target_schema,
            "transforms": self.transforms,
        }
        current.update(changes)
        return ModelSpec(**current)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "feature_schema": self.feature_schema.describe(),
            "hyperparameters": dict(sorted(self.hyperparameters.items())),
            "missing_values": self.missing_values.value,
            "model": self.model,
            "notes": list(self.notes),
            "seed": self.seed,
            "spec_id": self.spec_id,
            "target_schema": self.target_schema.describe(),
            "transform_id": self.transform_id,
            "transforms": self.transforms.describe(),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ModelSpec:
        """Rebuild a specification from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The specification, with an **empty** transform pipeline: a pipeline is made
            of callables, and a document holds only their declared parameters. A caller
            restoring a specification in order to refit reconstructs the pipeline in
            their own code; a caller restoring one in order to *read* it has the
            recorded ``transforms`` description in the document.

        Raises:
            ModelSpecError: If the document is malformed.
        """
        try:
            return cls(
                model=str(payload["model"]),
                hyperparameters=dict(payload.get("hyperparameters", {})),
                feature_schema=FeatureSchema.from_dict(payload["feature_schema"]),
                target_schema=TargetSchema.from_dict(payload["target_schema"]),
                missing_values=MissingValuePolicy(
                    payload.get("missing_values", MissingValuePolicy.REFUSE.value)
                ),
                seed=None if payload.get("seed") is None else int(payload["seed"]),
                notes=tuple(str(item) for item in payload.get("notes", ())),
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "model-specification document is malformed"
            raise ModelSpecError(message, context={"detail": str(error)}, cause=error) from error

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the specification as JSON.

        Args:
            indent: Indentation, or ``None`` for the compact form.

        Returns:
            The document.
        """
        import json  # noqa: PLC0415 - keeps the import off the hot path

        return json.dumps(self.describe(), indent=indent, sort_keys=True, ensure_ascii=False)

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        return (
            f"model      {self.model}",
            f"spec       {self.spec_id}",
            f"task       {self.target_schema.task.value}",
            f"target     {self.target_schema.name} (horizon {self.target_schema.horizon})",
            f"features   {self.feature_schema.width}: {', '.join(self.feature_schema.names)}",
            f"transforms {self.transforms}",
            f"missing    {self.missing_values.value}",
            f"seed       {self.seed if self.seed is not None else '-'}",
        )

    def __str__(self) -> str:
        """Render the specification as its model and identity."""
        return f"{self.model} {self.spec_id}"
