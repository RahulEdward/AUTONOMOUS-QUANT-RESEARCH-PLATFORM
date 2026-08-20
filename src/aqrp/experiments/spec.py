"""What a study is, written down before it runs.

An :class:`ExperimentSpec` is the complete statement of a piece of research: the
question, the expectation, the data, the strategy, every configuration the work
was performed under, and the identifiers of the artefacts it was given. It is a
declaration, not an instruction - nothing in this module executes it, and nothing
in this module can.

**Every configuration arrives as a mapping, not as an object.** The dataset
manifest, the validation configuration, the execution and portfolio settings, the
statistics conventions, the robustness protocol, the optimisation specification:
each is a canonically serialisable payload the caller produced by calling
``describe()`` on the real thing. This module therefore imports none of the
modules whose work it records, which is what makes it structurally incapable of
invoking one - see ADR-0031. The cost is that the payloads are opaque here; the
benefit is that a recording layer can never become a research layer, and that a
record written today still reads under a build where those classes have changed
shape.

**Two identities, at two grains.** The question - objective and hypothesis - fixes
the :attr:`~ExperimentSpec.experiment_id`. Everything else fixes the
:attr:`~ExperimentSpec.experiment_version`. So "what have we tried on this
question?" is one lookup, and "was *this exact* study already run?" is another,
and neither is a search.

**Amending means versioning.** :meth:`ExperimentSpec.revise` returns a new
specification carrying an incremented revision and naming the one it supersedes.
There is no method that edits a specification in place, because there is no
frozen dataclass field that could be assigned - the immutability is the type's,
not a convention.

**Tags and metadata are outside every identity.** Labelling an experiment does not
create a new experiment. That is not a convenience; it is the property that stops
the archive from acquiring a second copy of a study every time somebody organises
it.

**Nothing here judges.** There is no field for a verdict, no field for a score,
and no place to record that a study "worked". What a study found is recorded as
artefacts and read by people.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.experiments.errors import ExperimentSpecError
from aqrp.experiments.identity import (
    canonical_payload,
    experiment_identity,
    experiment_version_identity,
)
from aqrp.experiments.provenance import CodeVersion, EnvironmentFingerprint, Provenance
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    sorted_mapping,
    sorted_tuple,
    stamp,
)
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["CONFIGURATION_SECTIONS", "ExperimentSpec"]

#: The configuration sections a specification carries, in the order a reader wants
#: them. Named here rather than inline because three separate things iterate over
#: them - the fingerprint, the renderer and the comparison - and a section that
#: reached one of those and not the others would be silently uncompared.
CONFIGURATION_SECTIONS: tuple[str, ...] = (
    "dataset",
    "validation",
    "strategy",
    "parameters",
    "execution",
    "portfolio",
    "statistics",
    "robustness",
    "optimization",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExperimentSpec:
    """The complete, immutable statement of one piece of research.

    Attributes:
        objective: What the study is trying to find out. Required: a study with no
            stated objective cannot be compared with another, cannot be judged
            against its own hypothesis, and is the form every post-hoc
            rationalisation takes.
        hypothesis: What was expected, ideally written before the work. Recorded
            verbatim and never checked against the outcome by this module.
        dataset_id: Which dataset, by its Module 017 identity.
        dataset_version: Which build of it. Separate from the identity because a
            rebuild that changed one bar changes every number downstream and
            changes nothing a reader would otherwise notice.
        validation: The Module 018 configuration and report, as a payload.
        strategy_id: The Module 016 registry identifier.
        strategy_fingerprint: The strategy's own content fingerprint.
        parameters: The parameter configuration the strategy ran under.
        execution: The Module 013/014 execution configuration - costs, slippage,
            fill timing.
        portfolio: The Module 015 sizing and risk configuration.
        statistics: The Module 019 conventions the metrics were measured under.
        robustness: The Module 020 protocol, as a payload.
        optimization: The Module 021 specification and result, as a payload. This
            module records what a search did; it never asks for one.
        seed: The root seed. ``None`` when the study declared none, which the
            reproducibility assessment reports rather than papering over.
        code_version: The build and revision the work ran under.
        environment: The interpreter and installed packages.
        source_artifact_ids: Artefacts this specification was built from.
        provenance: Where this record came from.
        tags: Free-form labels. Outside every identity.
        metadata: Arbitrary structured metadata. Outside every identity.
        revision: The revision ordinal. Bumped by :meth:`revise`.
        supersedes: The experiment version this one replaces, if any.

    Raises:
        ExperimentSpecError: If the objective is empty, if the revision is not
            positive, or if any payload is not canonically serialisable.

    Example:
        >>> spec = ExperimentSpec(objective="does the 20/50 cross survive costs?")
        >>> spec.experiment_id.startswith("xp-")
        True
        >>> spec.experiment_id == spec.tagged("reviewed").experiment_id
        True
    """

    objective: str
    hypothesis: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    validation: Mapping[str, Any] = field(default_factory=dict)
    strategy_id: str = ""
    strategy_fingerprint: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    execution: Mapping[str, Any] = field(default_factory=dict)
    portfolio: Mapping[str, Any] = field(default_factory=dict)
    statistics: Mapping[str, Any] = field(default_factory=dict)
    robustness: Mapping[str, Any] = field(default_factory=dict)
    optimization: Mapping[str, Any] = field(default_factory=dict)
    seed: int | None = None
    code_version: CodeVersion = field(default_factory=CodeVersion)
    environment: EnvironmentFingerprint = field(default_factory=EnvironmentFingerprint)
    source_artifact_ids: tuple[str, ...] = ()
    provenance: Provenance = field(default_factory=Provenance)
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    revision: int = 1
    supersedes: str = ""

    def __post_init__(self) -> None:
        """Validate the specification where it is built.

        Raises:
            ExperimentSpecError: If the objective is blank, the revision is not
                positive, or a payload cannot be canonically serialised.
        """
        if not self.objective.strip():
            message = "an experiment must state its objective"
            raise ExperimentSpecError(message, context={"field": "objective"})
        if self.revision < 1:
            message = "an experiment revision starts at 1"
            raise ExperimentSpecError(
                message, context={"field": "revision", "value": self.revision}
            )
        for section in CONFIGURATION_SECTIONS:
            payload = getattr(self, section, None)
            if isinstance(payload, dict):
                canonical_payload(payload, field=section)
        canonical_payload(dict(self.metadata), field="metadata")

    # -- identity ---------------------------------------------------------

    @property
    def experiment_id(self) -> str:
        """Return the identifier of the research question.

        Returns:
            The ``xp-`` identifier over the objective and hypothesis alone. Every
            version and every run of this question shares it.
        """
        return experiment_identity(objective=self.objective, hypothesis=self.hypothesis)

    @property
    def experiment_version(self) -> str:
        """Return the identifier of this exact specification.

        Returns:
            The ``xv-`` identifier over the question, every configuration section,
            the seed, the code and environment, the input artefacts, the revision
            and the version superseded. Tags and metadata are excluded.
        """
        return experiment_version_identity(
            self.experiment_id,
            self.configuration(),
            revision=self.revision,
            supersedes=self.supersedes,
        )

    def configuration(self) -> dict[str, Any]:
        """Return every identity-bearing configuration, as one mapping.

        Returns:
            The dataset, validation, strategy, parameters, execution, portfolio,
            statistics, robustness and optimisation payloads, plus the seed, the
            code and environment fingerprints and the source artefacts. This is
            exactly what the version identity covers, exposed so a caller can see
            it rather than infer it.
        """
        return {
            "dataset": {"id": self.dataset_id, "version": self.dataset_version},
            "validation": sorted_mapping(self.validation),
            "strategy": {"id": self.strategy_id, "fingerprint": self.strategy_fingerprint},
            "parameters": sorted_mapping(self.parameters),
            "execution": sorted_mapping(self.execution),
            "portfolio": sorted_mapping(self.portfolio),
            "statistics": sorted_mapping(self.statistics),
            "robustness": sorted_mapping(self.robustness),
            "optimization": sorted_mapping(self.optimization),
            "seed": self.seed,
            "code_version": self.code_version.fingerprint(),
            "environment": self.environment.fingerprint(),
            "dependencies": self.environment.dependency_fingerprint(),
            "source_artifacts": sorted_tuple(self.source_artifact_ids),
        }

    def fingerprint(self) -> str:
        """Return the digest of this specification.

        Returns:
            A digest over the question and the configuration. Identical to another
            specification's exactly when the two would run the same study, whatever
            they are tagged and whenever they were written.
        """
        return hash_value(
            {
                "experiment": self.experiment_id,
                "version": self.experiment_version,
            }
        )

    # -- derivation -------------------------------------------------------

    def revise(self, **changes: Any) -> ExperimentSpec:
        """Return a new specification superseding this one.

        The only supported way to change a study. The result carries the next
        revision ordinal and names this version in ``supersedes``, so the archive
        holds both and can say which came from which. This specification is
        untouched.

        Args:
            **changes: Fields to replace. ``revision`` and ``supersedes`` are set
                by this method and are refused as arguments, because a caller who
                could set them could write a revision chain that never happened.

        Returns:
            The superseding specification.

        Raises:
            ExperimentSpecError: If ``revision`` or ``supersedes`` was supplied.

        Example:
            >>> first = ExperimentSpec(objective="q", parameters={"n": 20})
            >>> second = first.revise(parameters={"n": 50})
            >>> second.revision, second.supersedes == first.experiment_version
            (2, True)
        """
        reserved = {"revision", "supersedes"} & set(changes)
        if reserved:
            message = "revision and supersedes are set by revise() and cannot be supplied"
            raise ExperimentSpecError(message, context={"fields": sorted(reserved)})
        return replace(
            self,
            revision=self.revision + 1,
            supersedes=self.experiment_version,
            **changes,
        )

    def tagged(self, *tags: str) -> ExperimentSpec:
        """Return a copy carrying additional tags.

        Args:
            *tags: Labels to add. Sorted and de-duplicated.

        Returns:
            The tagged specification. Its identifiers are unchanged - which is the
            point, and is checked by the example on this class.
        """
        return replace(self, tags=sorted_tuple((*self.tags, *tags)))

    # -- serialisation ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "objective": self.objective,
                "hypothesis": self.hypothesis,
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "validation": sorted_mapping(self.validation),
                "strategy_id": self.strategy_id,
                "strategy_fingerprint": self.strategy_fingerprint,
                "parameters": sorted_mapping(self.parameters),
                "execution": sorted_mapping(self.execution),
                "portfolio": sorted_mapping(self.portfolio),
                "statistics": sorted_mapping(self.statistics),
                "robustness": sorted_mapping(self.robustness),
                "optimization": sorted_mapping(self.optimization),
                "seed": self.seed,
                "code_version": self.code_version.to_dict(),
                "environment": self.environment.to_dict(),
                "source_artifact_ids": list(self.source_artifact_ids),
                "provenance": self.provenance.to_dict(),
                "tags": list(self.tags),
                "metadata": sorted_mapping(self.metadata),
                "revision": self.revision,
                "supersedes": self.supersedes,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ExperimentSpec:
        """Rebuild a specification from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed specification, identical to the original including
            every identifier it derives.

        Raises:
            ExperimentSpecError: If the schema version is unknown, or the rebuilt
                specification is invalid.
        """
        read_schema_version(payload, record="experiment_spec")
        seed = payload.get("seed")
        return cls(
            objective=field_str(payload, "objective"),
            hypothesis=field_str(payload, "hypothesis"),
            dataset_id=field_str(payload, "dataset_id"),
            dataset_version=field_str(payload, "dataset_version"),
            validation=field_mapping(payload, "validation"),
            strategy_id=field_str(payload, "strategy_id"),
            strategy_fingerprint=field_str(payload, "strategy_fingerprint"),
            parameters=field_mapping(payload, "parameters"),
            execution=field_mapping(payload, "execution"),
            portfolio=field_mapping(payload, "portfolio"),
            statistics=field_mapping(payload, "statistics"),
            robustness=field_mapping(payload, "robustness"),
            optimization=field_mapping(payload, "optimization"),
            seed=None if seed is None else int(seed),
            code_version=CodeVersion.from_dict(field_mapping(payload, "code_version")),
            environment=EnvironmentFingerprint.from_dict(field_mapping(payload, "environment")),
            source_artifact_ids=field_tuple(payload, "source_artifact_ids"),
            provenance=Provenance.from_dict(field_mapping(payload, "provenance")),
            tags=field_tuple(payload, "tags"),
            metadata=field_mapping(payload, "metadata"),
            revision=int(payload.get("revision", 1)),
            supersedes=field_str(payload, "supersedes"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping, with its identities."""
        return {
            **self.to_dict(),
            "experiment_id": self.experiment_id,
            "experiment_version": self.experiment_version,
            "code_version": self.code_version.describe(),
            "environment": self.environment.describe(),
            "provenance": self.provenance.describe(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the specification as a JSON document.

        Args:
            indent: Indentation width; ``None`` for a compact document.

        Returns:
            The canonical JSON text - the form that round-trips, not the rendered
            one.
        """
        return dump_json(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, text: str) -> ExperimentSpec:
        """Rebuild a specification from a JSON document.

        Args:
            text: The document produced by :meth:`to_json`.

        Returns:
            The reconstructed specification.

        Raises:
            ExperimentSpecError: If the document is not a mapping, or its schema
                version is unknown.
        """
        parsed = load_json(text)
        if not isinstance(parsed, dict):
            message = "an experiment specification document must be a JSON object"
            raise ExperimentSpecError(message, context={"type": type(parsed).__name__})
        return cls.from_dict(parsed)

    # -- rendering --------------------------------------------------------

    def lines(self) -> tuple[str, ...]:
        """Return the specification as lines, for a terminal."""
        rows = [
            f"objective   {self.objective}",
            f"hypothesis  {self.hypothesis or '(none stated)'}",
            f"experiment  {self.experiment_id}",
            f"version     {self.experiment_version} (revision {self.revision})",
            f"dataset     {self.dataset_id or '(none)'} @ {self.dataset_version or '(none)'}",
            f"strategy    {self.strategy_id or '(none)'} {self.strategy_fingerprint}".rstrip(),
            f"seed        {'(none declared)' if self.seed is None else self.seed}",
            f"code        {self.code_version}",
            f"environment {self.environment}",
        ]
        if self.supersedes:
            rows.append(f"supersedes  {self.supersedes}")
        if self.tags:
            rows.append(f"tags        {', '.join(self.tags)}")
        return tuple(rows)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.experiment_id} r{self.revision}: {self.objective}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ExperimentSpec(experiment_id={self.experiment_id!r}, "
            f"experiment_version={self.experiment_version!r}, revision={self.revision})"
        )
