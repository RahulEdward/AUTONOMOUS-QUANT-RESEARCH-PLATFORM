"""The stored, fitted model: immutable, self-verifying, and complete enough to restore.

A :class:`ModelArtifact` holds everything about a fit that outlives the process: the
model identity, the configuration, the fitted parameters, the feature and target
schemas, the transform pipeline's learned state, the dataset identity and version, the
split identity, the seed, the provenance, the engine version and a fingerprint over all
of it.

**It is a document, not a pickle.** Every field serialises to canonical JSON and round-
trips. Nothing here writes executable code into a file, and nothing here reads one:
:meth:`ModelArtifact.restore` rebuilds a model by asking a *registry* for a factory by
name and handing it recorded parameters. An artefact from an untrusted source can
therefore do nothing worse than fail to restore, which is the whole reason to refuse
pickle for stored models.

**The fingerprint is over the content, and it is checked on load.** An artefact whose
recorded fingerprint does not match what it holds was edited after it was written, and
nothing in it can be believed after that — including the parts that look fine. Loading
refuses rather than warning.

**The feature schema is checked before any prediction.** By identity, which covers the
names, their order and Module 017's per-column fingerprints. A model restored and
handed a matrix of the right width but the wrong columns produces numbers that look
entirely normal, and this is the check that stops it.

**Determinism is recorded, not assumed.** An artefact says whether its fit was
deterministic, seeded, or unknown-because-an-adapter-produced-it. A reader deciding
whether a rerun should reproduce it gets an answer rather than an implication.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
from aqrp.ml.errors import ArtifactError, ArtifactIncompatibleError
from aqrp.ml.identity import (
    ARTIFACT_SCHEMA_VERSION,
    ML_ENGINE_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    artifact_identity,
    canonical_payload,
    content_digest,
)
from aqrp.ml.schema import FeatureSchema, TargetSchema
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "ArtifactStore",
    "FilesystemArtifactStore",
    "InMemoryArtifactStore",
    "ModelArtifact",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelArtifact:
    """One fitted model, stored.

    Attributes:
        fit_id: What was fitted — computable before the solver ran.
        model: The registered model name, for restoring it.
        family: What kind of arithmetic it does.
        task: What kind of prediction it makes.
        hyperparameters: The configuration that produced it, as resolved.
        parameters: The fitted state.
        feature_schema: The ordered columns it was fitted against.
        target_schema: What it predicts.
        transform_state: The fitted transform pipeline's description, so that a
            restored model preprocesses new data exactly as the training data was
            preprocessed. Without it a restored model is fitted on standardised inputs
            and predicts on raw ones.
        dataset_id: Which dataset.
        dataset_version: Which build of it.
        split_id: The Module 017 split plan's fingerprint.
        seed: The declared seed, or ``None``.
        determinism: How reproducible the fit was.
        training_rows: How many observations it saw.
        engine_version: The build that fitted it.
        schema_version: The document shape.
        provenance: Where it came from — the caller's own account.
        metadata: Free-form structured detail. Outside the identity.

    Raises:
        ArtifactError: If the model name is blank, or a payload is not canonically
            serialisable.

    Example:
        >>> from aqrp.ml.enums import ModelFamily, TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> artifact = ModelArtifact(
        ...     fit_id="ft-1",
        ...     model="baseline",
        ...     family=ModelFamily.BASELINE,
        ...     task=TaskKind.REGRESSION,
        ...     parameters={"constant": 2.0},
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> artifact.artifact_id.startswith("ma-")
        True
        >>> ModelArtifact.from_dict(artifact.to_dict()).artifact_id == artifact.artifact_id
        True
    """

    fit_id: str
    model: str
    family: ModelFamily
    task: TaskKind
    parameters: Mapping[str, Any]
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    hyperparameters: Mapping[str, Any] = field(default_factory=dict)
    transform_state: Mapping[str, Any] = field(default_factory=dict)
    dataset_id: str = ""
    dataset_version: str = ""
    split_id: str = ""
    seed: int | None = None
    determinism: DeterminismLevel = DeterminismLevel.DETERMINISTIC
    training_rows: int = 0
    engine_version: str = ML_ENGINE_VERSION
    schema_version: str = ARTIFACT_SCHEMA_VERSION
    provenance: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the artefact where it is built.

        Raises:
            ArtifactError: If the model name is blank or a payload is not serialisable.
        """
        if not self.model.strip():
            message = "an artefact must name the model it restores"
            raise ArtifactError(message, context={"field": "model"})
        for name in ("parameters", "hyperparameters", "transform_state", "metadata"):
            try:
                canonical_payload(dict(getattr(self, name)), field=name)
            except Exception as error:
                message = f"the artefact's {name} cannot be serialised"
                raise ArtifactError(message, context={"field": name}, cause=error) from error

    @property
    def parameter_digest(self) -> str:
        """Return the digest of the fitted parameters alone."""
        return content_digest(dict(self.parameters), field="parameters")

    @property
    def artifact_id(self) -> str:
        """Return the artefact's identity.

        Returns:
            The ``ma-`` identifier, over the fit identity and the parameter digest. Two
            artefacts sharing a fit identity and differing here mean the solver is not
            deterministic — which is a fact worth being able to discover rather than one
            an identity should paper over.
        """
        return artifact_identity(fit_id=self.fit_id, parameter_digest=self.parameter_digest)

    def fingerprint(self) -> str:
        """Return the digest of everything the artefact asserts.

        Returns:
            The digest. Covers the identity, the model, the configuration, the
            parameters, both schemas, the transform state, the dataset and split
            identities, the seed and the engine version. It does **not** cover the
            metadata or the provenance: annotating a stored model must not make it a
            different model.
        """
        return hash_value(
            {
                "artifact_id": self.artifact_id,
                "dataset": [self.dataset_id, self.dataset_version],
                "determinism": self.determinism.value,
                "engine": self.engine_version,
                "family": self.family.value,
                "feature_schema": self.feature_schema.schema_id,
                "fit_id": self.fit_id,
                "hyperparameters": dict(sorted(self.hyperparameters.items())),
                "kind": "ml-model-artifact",
                "model": self.model,
                "parameters": self.parameter_digest,
                "schema": self.schema_version,
                "seed": self.seed,
                "split_id": self.split_id,
                "target_schema": self.target_schema.describe(),
                "task": self.task.value,
                "training_rows": self.training_rows,
                "transform_state": dict(self.transform_state),
            }
        )

    def check_compatible(self, feature_schema: FeatureSchema) -> None:
        """Refuse a prediction against columns this model was not fitted on.

        Args:
            feature_schema: What the caller is about to predict on.

        Raises:
            ArtifactIncompatibleError: If the schema identities differ. Compared by
                identity rather than by width: two matrices of equal width holding
                different columns is the mistake that produces confident nonsense, and
                a width check would pass it.
        """
        if not self.feature_schema.matches(feature_schema):
            message = (
                "this model was fitted against different columns; predicting on these "
                "would produce numbers that look normal and mean nothing"
            )
            raise ArtifactIncompatibleError(
                message,
                context={
                    "artifact_id": self.artifact_id,
                    "fitted_on": self.feature_schema.schema_id,
                    "offered": feature_schema.schema_id,
                    "fitted_names": list(self.feature_schema.names),
                    "offered_names": list(feature_schema.names),
                },
            )

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document, fingerprint included."""
        return {
            "artifact_id": self.artifact_id,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "determinism": self.determinism.value,
            "engine_version": self.engine_version,
            "family": self.family.value,
            "feature_schema": self.feature_schema.describe(),
            "fingerprint": self.fingerprint(),
            "fit_id": self.fit_id,
            "hyperparameters": dict(sorted(self.hyperparameters.items())),
            "metadata": dict(self.metadata),
            "model": self.model,
            "parameters": dict(self.parameters),
            "provenance": dict(self.provenance),
            "schema_version": self.schema_version,
            "seed": self.seed,
            "split_id": self.split_id,
            "target_schema": self.target_schema.describe(),
            "task": self.task.value,
            "training_rows": self.training_rows,
            "transform_state": dict(self.transform_state),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ModelArtifact:
        """Rebuild an artefact from its document, verifying the fingerprint.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The artefact.

        Raises:
            ArtifactError: If the document is malformed.
            ArtifactIncompatibleError: If the schema version is unknown to this build,
                or the recorded fingerprint does not match the content — which means the
                document was edited after it was written.
        """
        schema_version = str(payload.get("schema_version", ARTIFACT_SCHEMA_VERSION))
        if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            message = "this build does not know that artefact schema version"
            raise ArtifactIncompatibleError(
                message,
                context={
                    "schema_version": schema_version,
                    "supported": list(SUPPORTED_SCHEMA_VERSIONS),
                },
            )
        try:
            artifact = cls(
                fit_id=str(payload["fit_id"]),
                model=str(payload["model"]),
                family=ModelFamily(payload["family"]),
                task=TaskKind(payload["task"]),
                parameters=dict(payload["parameters"]),
                feature_schema=FeatureSchema.from_dict(payload["feature_schema"]),
                target_schema=TargetSchema.from_dict(payload["target_schema"]),
                hyperparameters=dict(payload.get("hyperparameters", {})),
                transform_state=dict(payload.get("transform_state", {})),
                dataset_id=str(payload.get("dataset_id", "")),
                dataset_version=str(payload.get("dataset_version", "")),
                split_id=str(payload.get("split_id", "")),
                seed=None if payload.get("seed") is None else int(payload["seed"]),
                determinism=DeterminismLevel(
                    payload.get("determinism", DeterminismLevel.DETERMINISTIC.value)
                ),
                training_rows=int(payload.get("training_rows", 0)),
                engine_version=str(payload.get("engine_version", ML_ENGINE_VERSION)),
                schema_version=schema_version,
                provenance=dict(payload.get("provenance", {})),
                metadata=dict(payload.get("metadata", {})),
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "artefact document is malformed"
            raise ArtifactError(message, context={"detail": str(error)}, cause=error) from error
        recorded = str(payload.get("fingerprint", ""))
        if recorded and recorded != artifact.fingerprint():
            message = (
                "the artefact's recorded fingerprint does not match its content; the "
                "document was edited after it was written"
            )
            raise ArtifactIncompatibleError(
                message, context={"recorded": recorded, "derived": artifact.fingerprint()}
            )
        return artifact

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the artefact as JSON.

        Args:
            indent: Indentation, or ``None`` for the compact form.

        Returns:
            The document, keys sorted, so two writes of one artefact are byte-identical.
        """
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> ModelArtifact:
        """Rebuild an artefact from JSON.

        Args:
            text: A document produced by :meth:`to_json`.

        Returns:
            The artefact.

        Raises:
            ArtifactError: If the text is not JSON, or is not an artefact.
            ArtifactIncompatibleError: If the fingerprint does not match.
        """
        try:
            payload = json.loads(text)
        except ValueError as error:
            message = "artefact document is not valid JSON"
            raise ArtifactError(message, context={"detail": str(error)}, cause=error) from error
        if not isinstance(payload, dict):
            message = "an artefact document is a JSON object"
            raise ArtifactError(message, context={"type": type(payload).__name__})
        return cls.from_dict(payload)

    def describe(self, *, parameters: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable summary.

        Args:
            parameters: Whether to include the fitted state. Excluded by default: a
                tree's node list is long, and the digest is what a reader is checking.

        Returns:
            The summary.
        """
        described = self.to_dict()
        if not parameters:
            described["parameters"] = {"digest": self.parameter_digest}
        return described

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one field per line."""
        return (
            f"artifact   {self.artifact_id}",
            f"fit        {self.fit_id}",
            f"model      {self.model} [{self.family.value}]",
            f"task       {self.task.value}",
            f"features   {self.feature_schema.width}: {', '.join(self.feature_schema.names)}",
            f"target     {self.target_schema.name}",
            f"dataset    {self.dataset_id or '-'} @ {self.dataset_version or '-'}",
            f"rows       {self.training_rows}",
            f"seed       {self.seed if self.seed is not None else '-'}",
            f"determinism {self.determinism.value}",
            f"engine     {self.engine_version}",
        )

    def __str__(self) -> str:
        """Render the artefact as its identity and model."""
        return f"{self.artifact_id} ({self.model})"


@runtime_checkable
class ArtifactStore(Protocol):
    """Where fitted models live."""

    def put(self, artifact: ModelArtifact) -> None:
        """Store an artefact, replacing any earlier one with the same identity.

        Args:
            artifact: The artefact.

        Raises:
            ArtifactError: If it cannot be written.
        """
        ...

    def get(self, artifact_id: str) -> ModelArtifact:
        """Return one artefact.

        Args:
            artifact_id: Its identity.

        Returns:
            The artefact.

        Raises:
            ArtifactError: If there is none, or it cannot be read.
        """
        ...

    def has(self, artifact_id: str) -> bool:
        """Return whether an artefact is stored.

        Args:
            artifact_id: Its identity.

        Returns:
            Whether it exists.
        """
        ...

    def list_ids(self) -> tuple[str, ...]:
        """Return every stored identity, sorted."""
        ...


class InMemoryArtifactStore:
    """Keeps artefacts in a dictionary.

    Right for a script or a session, wrong for anything that must survive a restart.

    Example:
        >>> InMemoryArtifactStore().list_ids()
        ()
    """

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[ModelArtifact] = ()) -> None:
        """Build a store.

        Args:
            items: Artefacts to start with.
        """
        self._items: dict[str, ModelArtifact] = {item.artifact_id: item for item in items}

    def put(self, artifact: ModelArtifact) -> None:
        """Store an artefact, replacing any earlier one with the same identity.

        Args:
            artifact: The artefact. Identity is content-derived, so storing the same
                artefact twice is a no-op rather than a collision.
        """
        self._items[artifact.artifact_id] = artifact

    def get(self, artifact_id: str) -> ModelArtifact:
        """Return one artefact.

        Args:
            artifact_id: Its identity.

        Returns:
            The artefact.

        Raises:
            ArtifactError: If there is none.
        """
        try:
            return self._items[artifact_id]
        except KeyError as error:
            message = "no artefact is stored under that identity"
            raise ArtifactError(
                message, context={"artifact_id": artifact_id}, cause=error
            ) from error

    def has(self, artifact_id: str) -> bool:
        """Return whether an artefact is stored."""
        return artifact_id in self._items

    def list_ids(self) -> tuple[str, ...]:
        """Return every stored identity, sorted."""
        return tuple(sorted(self._items))

    def __len__(self) -> int:
        """Return how many artefacts are held."""
        return len(self._items)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"InMemoryArtifactStore({len(self._items)} artefact(s))"


class FilesystemArtifactStore:
    """Keeps artefacts as canonical JSON files in a directory.

    One file per artefact, named by identity, so the directory can be listed from a
    shell, committed to version control and diffed. Writes go to a temporary file and
    are renamed into place, so a process that dies mid-write leaves the previous
    artefact intact rather than a truncated one — which would fail its own fingerprint
    check and cost the fit it was protecting.

    Example:
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as directory:
        ...     FilesystemArtifactStore(directory).list_ids()
        ()
    """

    __slots__ = ("_root",)

    def __init__(self, root: Path | str) -> None:
        """Build a store over a directory.

        Args:
            root: The directory. Created if absent.

        Raises:
            ArtifactError: If the directory cannot be created.
        """
        self._root = Path(root)
        try:
            self._root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            message = "the artefact directory cannot be created"
            raise ArtifactError(message, context={"path": str(self._root)}, cause=error) from error

    @property
    def root(self) -> Path:
        """Return the directory artefacts live in."""
        return self._root

    def _path(self, artifact_id: str) -> Path:
        """Return the file one artefact lives in.

        Args:
            artifact_id: Its identity.

        Returns:
            The path.

        Raises:
            ArtifactError: If the identity is not a safe filename. Artefact identities
                are ``ma-`` plus a hex digest, so they always are; the check is here
                because a caller can pass any string.
        """
        if (
            not artifact_id
            or "/" in artifact_id
            or "\\" in artifact_id
            or artifact_id in {".", ".."}
        ):
            message = "that is not a usable artefact identity"
            raise ArtifactError(message, context={"artifact_id": artifact_id})
        return self._root / f"{artifact_id}.json"

    def put(self, artifact: ModelArtifact) -> None:
        """Store an artefact, replacing any earlier one with the same identity.

        Args:
            artifact: The artefact.

        Raises:
            ArtifactError: If it cannot be written.
        """
        path = self._path(artifact.artifact_id)
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(artifact.to_json(), encoding="utf-8")
            temporary.replace(path)
        except OSError as error:
            message = "the artefact cannot be written"
            raise ArtifactError(message, context={"path": str(path)}, cause=error) from error

    def get(self, artifact_id: str) -> ModelArtifact:
        """Return one artefact.

        Args:
            artifact_id: Its identity.

        Returns:
            The artefact.

        Raises:
            ArtifactError: If there is none, or it cannot be read.
            ArtifactIncompatibleError: If its fingerprint does not match its content.
        """
        path = self._path(artifact_id)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            message = "no artefact is stored under that identity"
            raise ArtifactError(
                message, context={"artifact_id": artifact_id, "path": str(path)}, cause=error
            ) from error
        except OSError as error:
            message = "the artefact cannot be read"
            raise ArtifactError(message, context={"path": str(path)}, cause=error) from error
        return ModelArtifact.from_json(text)

    def has(self, artifact_id: str) -> bool:
        """Return whether an artefact is stored."""
        return self._path(artifact_id).is_file()

    def list_ids(self) -> tuple[str, ...]:
        """Return every stored identity, sorted."""
        return tuple(sorted(path.stem for path in self._root.glob("*.json")))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"FilesystemArtifactStore({str(self._root)!r})"
