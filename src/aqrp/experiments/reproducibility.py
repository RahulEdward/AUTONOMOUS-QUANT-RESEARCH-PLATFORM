"""Everything needed to set a run up again, and an honest word for how much of it is here.

The platform's central promise is that a recorded result can be reproduced. A
promise like that is worth exactly as much as the mechanism that refuses to make
it when it cannot be kept, so that mechanism is this module.

**A** :class:`RunManifest` **is the envelope.** Dataset identity and version,
strategy fingerprint, parameters, the execution, portfolio and statistics
configurations, the robustness protocol, the optimisation specification, the root
seed, the code version, the package versions, the environment fingerprint and the
digest of every input artefact. Thirteen components, listed once in
:data:`REQUIRED_COMPONENTS` and :data:`RECORDED_COMPONENTS` so that the assessment,
the renderer and the comparison all read the same list.

**Three levels, and ``EXACT`` is hard to get.** It requires every one of the
required components, and it requires the code version to be *pinned* - a recorded
revision with a clean working tree. A dirty tree is not reproducible from its
revision however precise the hash is, because the hash does not describe what ran.

**``EXACT`` is a statement about the record, not a promise about the world.** It
says this archive holds every input this module knows how to demand. It does not
say the vendor still serves the same bars, that the wheel still builds, or that
the same floating-point sum comes out. Those are real, they are outside what a
recording layer can know, and the assessment says so in a standing note rather
than letting the word "exact" quietly imply otherwise.

**Nothing here re-executes anything.** There is no ``reproduce()``, and there will
not be one in this module: re-running a recorded study means invoking the engine,
the cost models, the portfolio and possibly a search, which is orchestration and
belongs to the module above this one. Recording and re-executing in the same layer
is how a recorder becomes a research engine - see ADR-0031.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import ReproducibilityLevel
from aqrp.experiments.identity import canonical_payload
from aqrp.experiments.provenance import CodeVersion, EnvironmentFingerprint
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    read_schema_version,
    sorted_mapping,
    stamp,
)
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.experiments.run import RunRecord
    from aqrp.experiments.spec import ExperimentSpec

__all__ = [
    "RECORDED_COMPONENTS",
    "REPRODUCIBILITY_NOTE",
    "REQUIRED_COMPONENTS",
    "ReproducibilityAssessment",
    "RunManifest",
]

#: The components without which a run cannot be set up again. Every one of them
#: changes what the run would compute, and no default can stand in for any of
#: them: a missing seed is not "probably zero", and an unrecorded cost model is
#: not "probably the same one".
REQUIRED_COMPONENTS: Final[tuple[str, ...]] = (
    "dataset_id",
    "dataset_version",
    "strategy_fingerprint",
    "parameters",
    "execution",
    "portfolio",
    "statistics",
    "seed",
    "code_version",
    "environment",
    "dependencies",
)

#: Components recorded and not required. A study with no perturbation protocol and
#: no search is a perfectly ordinary study, and demanding them would make ``EXACT``
#: unreachable for the majority of honest runs - which would make the word
#: meaningless, which is the failure this whole module exists to avoid.
RECORDED_COMPONENTS: Final[tuple[str, ...]] = (
    "validation",
    "robustness",
    "optimization",
    "input_artifacts",
)

#: Printed on every assessment. ``EXACT`` describes the completeness of the
#: record; it is not a claim that re-running will reproduce the numbers, which
#: depends on things no recording layer can observe.
REPRODUCIBILITY_NOTE: Final[str] = (
    "A reproducibility level describes this record, not the world. EXACT means "
    "every required input is recorded here. It does not promise that the data "
    "vendor still serves identical bars, that the pinned dependencies still "
    "build, or that the same floating-point results are obtained on different "
    "hardware. This module records inputs; it does not re-execute anything."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReproducibilityAssessment:
    """What the envelope holds, what it is missing, and the resulting level.

    Attributes:
        level: ``EXACT``, ``PARTIAL`` or ``UNKNOWN``.
        present: The required components that are recorded, in order.
        missing: The required components that are not. Always listed - "partial"
            without the list is a shrug.
        recorded: The optional components that happen to be present.
        notes: Standing caveats, including :data:`REPRODUCIBILITY_NOTE`.

    Example:
        >>> assessment = ReproducibilityAssessment(
        ...     level=ReproducibilityLevel.PARTIAL, present=("seed",), missing=("dataset_id",)
        ... )
        >>> str(assessment)
        'partial: 1 of 2 required component(s) recorded'
    """

    level: ReproducibilityLevel
    present: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    recorded: tuple[str, ...] = ()
    notes: tuple[str, ...] = (REPRODUCIBILITY_NOTE,)

    @property
    def is_exact(self) -> bool:
        """Return whether every required component is recorded."""
        return self.level is ReproducibilityLevel.EXACT

    def describe(self) -> dict[str, Any]:
        """Return the assessment as a JSON-ready mapping."""
        return {
            "level": self.level.value,
            "present": list(self.present),
            "missing": list(self.missing),
            "recorded": list(self.recorded),
            "required_count": len(self.present) + len(self.missing),
            "notes": list(self.notes),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the assessment as lines, for a terminal."""
        rows = [f"level    {self.level.value}"]
        if self.missing:
            rows.append(f"missing  {', '.join(self.missing)}")
        if self.recorded:
            rows.append(f"also     {', '.join(self.recorded)}")
        return tuple(rows)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        total = len(self.present) + len(self.missing)
        return f"{self.level.value}: {len(self.present)} of {total} required component(s) recorded"


@dataclass(frozen=True, slots=True, kw_only=True)
class RunManifest:
    """The complete reproducibility envelope of one run.

    Attributes:
        experiment_id: The question.
        experiment_version: The specification.
        run_id: The execution.
        dataset_id: Which dataset.
        dataset_version: Which build of it.
        strategy_fingerprint: The strategy's content fingerprint.
        parameters: The parameter configuration.
        execution: The execution configuration.
        portfolio: The portfolio and risk configuration.
        statistics: The statistics conventions.
        validation: The data-validation configuration and report.
        robustness: The robustness protocol.
        optimization: The optimisation specification and result.
        seed: The root seed, or ``None`` when none was declared.
        code_version: The build and revision.
        environment: The interpreter and installed packages.
        input_artifact_digests: Input artefact identifier to content digest. The
            digests are what makes the envelope checkable: an identifier alone says
            which artefact was used, and the digest says whether it is still the
            same artefact.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> from aqrp.experiments.run import RunRecord
        >>> spec = ExperimentSpec(objective="q")
        >>> manifest = RunManifest.from_run(spec, RunRecord.create(spec))
        >>> manifest.assess().level
        <ReproducibilityLevel.UNKNOWN: 'unknown'>
    """

    experiment_id: str = ""
    experiment_version: str = ""
    run_id: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    strategy_fingerprint: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    execution: Mapping[str, Any] = field(default_factory=dict)
    portfolio: Mapping[str, Any] = field(default_factory=dict)
    statistics: Mapping[str, Any] = field(default_factory=dict)
    validation: Mapping[str, Any] = field(default_factory=dict)
    robustness: Mapping[str, Any] = field(default_factory=dict)
    optimization: Mapping[str, Any] = field(default_factory=dict)
    seed: int | None = None
    code_version: CodeVersion = field(default_factory=CodeVersion)
    environment: EnvironmentFingerprint = field(default_factory=EnvironmentFingerprint)
    input_artifact_digests: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_run(
        cls,
        spec: ExperimentSpec,
        run: RunRecord,
        *,
        input_artifact_digests: Mapping[str, str] | None = None,
    ) -> RunManifest:
        """Assemble the envelope from a specification and a run.

        Args:
            spec: The specification the run executed.
            run: The run.
            input_artifact_digests: Content digests of the run's inputs, keyed by
                artefact identifier. Supplied by the caller - or by the tracker,
                which looks them up in its registry - because this module never
                fetches an artefact it was not handed.

        Returns:
            The manifest. Nothing is invented: a field the specification left empty
            is empty here, and the assessment says so.
        """
        return cls(
            experiment_id=spec.experiment_id,
            experiment_version=spec.experiment_version,
            run_id=run.run_id,
            dataset_id=spec.dataset_id,
            dataset_version=spec.dataset_version,
            strategy_fingerprint=spec.strategy_fingerprint,
            parameters=sorted_mapping(spec.parameters),
            execution=sorted_mapping(spec.execution),
            portfolio=sorted_mapping(spec.portfolio),
            statistics=sorted_mapping(spec.statistics),
            validation=sorted_mapping(spec.validation),
            robustness=sorted_mapping(spec.robustness),
            optimization=sorted_mapping(spec.optimization),
            seed=spec.seed,
            code_version=spec.code_version,
            environment=spec.environment,
            input_artifact_digests=sorted_mapping(dict(input_artifact_digests or {})),
        )

    # -- assessment -------------------------------------------------------

    def _recorded(self, component: str) -> bool:
        """Return whether one named component is present.

        Args:
            component: A member of :data:`REQUIRED_COMPONENTS` or
                :data:`RECORDED_COMPONENTS`.

        Returns:
            Whether it holds anything. Two components are not a plain emptiness
            test and are worth reading: ``code_version`` additionally requires the
            revision to be pinned and the tree clean, and ``seed`` distinguishes a
            declared zero from an undeclared seed - ``0`` is a perfectly good seed
            and ``None`` is not a seed at all.

            A component this method does not know is absent rather than present.
            That direction is deliberate: an unknown name should never make an
            envelope look more complete than it is.
        """
        probes: dict[str, bool] = {
            "dataset_id": bool(self.dataset_id),
            "dataset_version": bool(self.dataset_version),
            "strategy_fingerprint": bool(self.strategy_fingerprint),
            "parameters": bool(self.parameters),
            "execution": bool(self.execution),
            "portfolio": bool(self.portfolio),
            "statistics": bool(self.statistics),
            "seed": self.seed is not None,
            "code_version": self.code_version.is_pinned,
            "environment": self.environment.is_recorded,
            "dependencies": bool(self.environment.dependencies),
            "validation": bool(self.validation),
            "robustness": bool(self.robustness),
            "optimization": bool(self.optimization),
            "input_artifacts": bool(self.input_artifact_digests),
        }
        return probes.get(component, False)

    def missing(self) -> tuple[str, ...]:
        """Return the required components that are not recorded."""
        return tuple(item for item in REQUIRED_COMPONENTS if not self._recorded(item))

    def present(self) -> tuple[str, ...]:
        """Return the required components that are recorded."""
        return tuple(item for item in REQUIRED_COMPONENTS if self._recorded(item))

    def level(self) -> ReproducibilityLevel:
        """Return how completely this run could be set up again.

        Returns:
            ``EXACT`` when nothing required is missing, ``UNKNOWN`` when nothing
            required is present, and ``PARTIAL`` in between. There is no fourth
            level and no threshold at which "mostly there" becomes ``EXACT``.
        """
        missing = self.missing()
        if not missing:
            return ReproducibilityLevel.EXACT
        if len(missing) == len(REQUIRED_COMPONENTS):
            return ReproducibilityLevel.UNKNOWN
        return ReproducibilityLevel.PARTIAL

    def assess(self) -> ReproducibilityAssessment:
        """Return the full assessment, with the missing components named.

        Returns:
            The assessment, carrying the standing note that ``EXACT`` describes the
            record rather than the world.
        """
        return ReproducibilityAssessment(
            level=self.level(),
            present=self.present(),
            missing=self.missing(),
            recorded=tuple(item for item in RECORDED_COMPONENTS if self._recorded(item)),
        )

    # -- identity and serialisation ---------------------------------------

    def fingerprint(self) -> str:
        """Return the digest of this envelope.

        Returns:
            A digest over every recorded component. Two runs whose manifests
            fingerprint alike were set up identically, which is the question a
            caller asks before spending an afternoon re-running one of them.
        """
        return hash_value(
            {
                "dataset": {"id": self.dataset_id, "version": self.dataset_version},
                "strategy": self.strategy_fingerprint,
                "parameters": sorted_mapping(self.parameters),
                "execution": sorted_mapping(self.execution),
                "portfolio": sorted_mapping(self.portfolio),
                "statistics": sorted_mapping(self.statistics),
                "validation": sorted_mapping(self.validation),
                "robustness": sorted_mapping(self.robustness),
                "optimization": sorted_mapping(self.optimization),
                "seed": self.seed,
                "code": self.code_version.fingerprint(),
                "environment": self.environment.fingerprint(),
                "inputs": sorted_mapping(self.input_artifact_digests),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "experiment_id": self.experiment_id,
                "experiment_version": self.experiment_version,
                "run_id": self.run_id,
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "strategy_fingerprint": self.strategy_fingerprint,
                "parameters": sorted_mapping(self.parameters),
                "execution": sorted_mapping(self.execution),
                "portfolio": sorted_mapping(self.portfolio),
                "statistics": sorted_mapping(self.statistics),
                "validation": sorted_mapping(self.validation),
                "robustness": sorted_mapping(self.robustness),
                "optimization": sorted_mapping(self.optimization),
                "seed": self.seed,
                "code_version": self.code_version.to_dict(),
                "environment": self.environment.to_dict(),
                "input_artifact_digests": sorted_mapping(self.input_artifact_digests),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> RunManifest:
        """Rebuild a manifest from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed manifest.

        Raises:
            ExperimentSpecError: If the schema version is unknown.
        """
        read_schema_version(payload, record="run_manifest")
        seed = payload.get("seed")
        return cls(
            experiment_id=field_str(payload, "experiment_id"),
            experiment_version=field_str(payload, "experiment_version"),
            run_id=field_str(payload, "run_id"),
            dataset_id=field_str(payload, "dataset_id"),
            dataset_version=field_str(payload, "dataset_version"),
            strategy_fingerprint=field_str(payload, "strategy_fingerprint"),
            parameters=field_mapping(payload, "parameters"),
            execution=field_mapping(payload, "execution"),
            portfolio=field_mapping(payload, "portfolio"),
            statistics=field_mapping(payload, "statistics"),
            validation=field_mapping(payload, "validation"),
            robustness=field_mapping(payload, "robustness"),
            optimization=field_mapping(payload, "optimization"),
            seed=None if seed is None else int(seed),
            code_version=CodeVersion.from_dict(field_mapping(payload, "code_version")),
            environment=EnvironmentFingerprint.from_dict(field_mapping(payload, "environment")),
            input_artifact_digests={
                key: str(value)
                for key, value in field_mapping(payload, "input_artifact_digests").items()
            },
        )

    def describe(self) -> dict[str, Any]:
        """Return the manifest as a JSON-ready mapping, with its assessment."""
        canonical_payload(self.to_dict(), field="manifest")
        return {
            **self.to_dict(),
            "code_version": self.code_version.describe(),
            "environment": self.environment.describe(),
            "reproducibility": self.assess().describe(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the manifest as a canonical JSON document."""
        return dump_json(self.to_dict(), indent=indent)

    def lines(self) -> tuple[str, ...]:
        """Return the manifest as lines, for a terminal."""
        return (
            f"run         {self.run_id}",
            f"dataset     {self.dataset_id or '(none)'} @ {self.dataset_version or '(none)'}",
            f"strategy    {self.strategy_fingerprint or '(none)'}",
            f"seed        {'(none declared)' if self.seed is None else self.seed}",
            f"code        {self.code_version}",
            f"environment {self.environment}",
            f"inputs      {len(self.input_artifact_digests)} artefact(s)",
            *self.assess().lines(),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.run_id or '(no run)'} {self.assess()}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"RunManifest(run_id={self.run_id!r}, level={self.level().value!r})"
