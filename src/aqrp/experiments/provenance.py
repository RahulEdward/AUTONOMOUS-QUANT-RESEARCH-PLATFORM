"""Where a record came from, and what it was produced by.

Provenance is the half of a research record that nobody thinks to write down and
everybody needs three years later. It answers four questions the numbers cannot:
which code produced this, which packages were installed while it did, which
interpreter it ran under, and who or what asked for it.

**What is deliberately not here.** No hostname, no username, no IP address, no
process identifier, no working directory, no environment variables. Three reasons,
in ascending order of importance: they leak, they change every run, and - the one
that matters - a caller would eventually put one in an identity, at which point
the same experiment recorded on two machines would be two experiments.

**Timestamps are recorded and never fingerprinted.** Every dataclass here that
carries one excludes it from :meth:`fingerprint`, so a record made this morning
and an identical record made last year have the same fingerprint and different
``recorded_at`` values. That is the only arrangement under which a caller can ask
"do we already have this?" before doing the work.
"""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import ActorKind
from aqrp.experiments.identity import canonical_payload
from aqrp.experiments.serialization import (
    field_mapping,
    field_str,
    sorted_mapping,
    timestamp_from_text,
    timestamp_to_text,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["Actor", "CodeVersion", "EnvironmentFingerprint", "Provenance"]

#: Used when a stored provenance carries no timestamp at all. The Unix epoch is
#: chosen over "now" deliberately: a document that lost its timestamp must not
#: silently acquire the time it was read, which would make an old record look new.
_EPOCH_TEXT: Final[str] = "1970-01-01T00:00:00+00:00"


@dataclass(frozen=True, slots=True, kw_only=True)
class CodeVersion:
    """Which build of the platform, and which revision of the source.

    Attributes:
        platform_version: The distribution version, for example ``0.4.1``.
        revision: The source revision - a git commit, usually. Empty when the
            caller did not supply one, and empty is recorded as empty rather than
            as a guess: a record that claims a revision it inferred is worse than
            one that admits it does not know.
        dirty: Whether the working tree had uncommitted changes when the code ran.
            A run from a dirty tree is not reproducible from its revision alone,
            and this flag is what makes the reproducibility assessment say so.
        module_versions: Per-module versions, for the modules whose own version
            reaches a result - the backtest engine, the statistics engine, the
            optimiser.

    Example:
        >>> CodeVersion(platform_version="0.4.1", revision="a1b2c3d").is_pinned
        True
    """

    platform_version: str = ""
    revision: str = ""
    dirty: bool = False
    module_versions: Mapping[str, str] = field(default_factory=dict)

    @property
    def is_pinned(self) -> bool:
        """Return whether the code this describes can be checked out again.

        Returns:
            ``True`` when a revision is recorded and the tree was clean. A dirty
            tree is not pinned however precise its revision is, because the
            revision does not describe what actually ran.
        """
        return bool(self.revision) and not self.dirty

    def fingerprint(self) -> str:
        """Return the digest of this code version."""
        return hash_value(
            {
                "platform": self.platform_version,
                "revision": self.revision,
                "dirty": self.dirty,
                "modules": dict(sorted(self.module_versions.items())),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "platform_version": self.platform_version,
            "revision": self.revision,
            "dirty": self.dirty,
            "module_versions": sorted_mapping(self.module_versions),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> CodeVersion:
        """Rebuild a code version from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed value.
        """
        return cls(
            platform_version=field_str(payload, "platform_version"),
            revision=field_str(payload, "revision"),
            dirty=bool(payload.get("dirty", False)),
            module_versions={
                key: str(value) for key, value in field_mapping(payload, "module_versions").items()
            },
        )

    def describe(self) -> dict[str, Any]:
        """Return the code version as a JSON-ready mapping."""
        return {
            **self.to_dict(),
            "is_pinned": self.is_pinned,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        revision = self.revision or "unknown-revision"
        return f"{self.platform_version or 'unknown'}@{revision}{'+dirty' if self.dirty else ''}"


@dataclass(frozen=True, slots=True, kw_only=True)
class EnvironmentFingerprint:
    """The interpreter and the installed packages a run happened inside.

    Attributes:
        python_version: The interpreter version, for example ``3.12.4``.
        implementation: ``cpython``, ``pypy``, and so on. Recorded separately
            because two interpreters at the same version number produce different
            floating-point results in places that matter.
        platform_tag: The OS and architecture, for example ``win32-amd64``. A
            *tag*, not a machine: it describes a class of machine and identifies
            none.
        dependencies: Installed package versions, name to version.
        extras: Anything else the caller considers part of the environment - a
            BLAS variant, a CUDA version, a locale.

    Example:
        >>> env = EnvironmentFingerprint(python_version="3.12.4", implementation="cpython")
        >>> env.fingerprint() == EnvironmentFingerprint(
        ...     python_version="3.12.4", implementation="cpython"
        ... ).fingerprint()
        True
    """

    python_version: str = ""
    implementation: str = ""
    platform_tag: str = ""
    dependencies: Mapping[str, str] = field(default_factory=dict)
    extras: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def capture(cls, *, dependencies: Mapping[str, str] | None = None) -> EnvironmentFingerprint:
        """Capture the running interpreter's description.

        Reads the interpreter version, its implementation and a platform tag, and
        nothing else. It does not read the hostname, the user, the process, the
        working directory or the environment variables - see this module's
        docstring for why.

        Dependencies are a parameter rather than something this method discovers,
        because discovering them means importing the metadata machinery and
        walking the installed distributions, whose result depends on when it is
        called relative to any dynamic install. A caller who wants them supplies
        the list they consider authoritative, and it is recorded verbatim.

        Args:
            dependencies: Package versions to record, name to version.

        Returns:
            The fingerprint of this interpreter.
        """
        return cls(
            python_version=platform.python_version(),
            implementation=sys.implementation.name,
            platform_tag=f"{sys.platform}-{platform.machine().lower()}",
            dependencies=dict(dependencies or {}),
        )

    @property
    def is_recorded(self) -> bool:
        """Return whether anything at all was recorded about the environment."""
        return bool(self.python_version or self.implementation or self.platform_tag)

    def fingerprint(self) -> str:
        """Return the digest of this environment."""
        return hash_value(
            {
                "python": self.python_version,
                "implementation": self.implementation,
                "platform": self.platform_tag,
                "dependencies": dict(sorted(self.dependencies.items())),
                "extras": dict(sorted(self.extras.items())),
            }
        )

    def dependency_fingerprint(self) -> str:
        """Return the digest of the installed packages alone.

        Returns:
            A digest over the dependency map only, so that two runs on different
            operating systems with identical packages can be recognised as having
            had identical packages.
        """
        return hash_value(dict(sorted(self.dependencies.items())))

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "python_version": self.python_version,
            "implementation": self.implementation,
            "platform_tag": self.platform_tag,
            "dependencies": sorted_mapping(self.dependencies),
            "extras": sorted_mapping(self.extras),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> EnvironmentFingerprint:
        """Rebuild an environment fingerprint from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed value.
        """
        return cls(
            python_version=field_str(payload, "python_version"),
            implementation=field_str(payload, "implementation"),
            platform_tag=field_str(payload, "platform_tag"),
            dependencies={
                key: str(value) for key, value in field_mapping(payload, "dependencies").items()
            },
            extras={key: str(value) for key, value in field_mapping(payload, "extras").items()},
        )

    def describe(self) -> dict[str, Any]:
        """Return the environment as a JSON-ready mapping."""
        return {
            **self.to_dict(),
            "dependency_fingerprint": self.dependency_fingerprint(),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.implementation or 'python'} {self.python_version or '?'} "
            f"on {self.platform_tag or '?'} ({len(self.dependencies)} package(s))"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Actor:
    """Who or what caused something to be recorded.

    Attributes:
        kind: Human, system, module, or honestly unknown.
        name: The actor's name - a person, a scheduler, a module identifier.
        detail: Anything else worth keeping, such as the command that was run.

    Example:
        >>> str(Actor(kind=ActorKind.MODULE, name="optimization"))
        'module:optimization'
    """

    kind: ActorKind = ActorKind.UNKNOWN
    name: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {"kind": self.kind.value, "name": self.name, "detail": self.detail}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Actor:
        """Rebuild an actor from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed value.
        """
        return cls(
            kind=ActorKind(field_str(payload, "kind", default=ActorKind.UNKNOWN.value)),
            name=field_str(payload, "name"),
            detail=field_str(payload, "detail"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the actor as a JSON-ready mapping."""
        return self.to_dict()

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.kind.value}:{self.name or 'anonymous'}"


@dataclass(frozen=True, slots=True, kw_only=True)
class Provenance:
    """The full origin of one record.

    Attributes:
        producer_module: The package that produced the thing being recorded, for
            example ``optimization``. A plain string rather than an import,
            because this module never imports the modules it records - see
            ADR-0031.
        producer_version: That module's own version.
        code_version: The build and revision.
        environment: The interpreter and packages.
        actor: Who asked for it.
        source: Free text describing where the content came from - a CLI command,
            a scheduled job, a notebook.
        recorded_at: When the record was written, UTC. Metadata: excluded from
            :meth:`fingerprint`, and therefore from every identity derived from it.
        metadata: Anything else structured the caller wants kept. Excluded from
            the fingerprint for the same reason tags are: it is how a record is
            found, not what it is.

    Example:
        >>> p = Provenance(producer_module="engine", producer_version="1.0.0")
        >>> p.fingerprint() == Provenance(
        ...     producer_module="engine", producer_version="1.0.0"
        ... ).fingerprint()
        True
    """

    producer_module: str = ""
    producer_version: str = ""
    code_version: CodeVersion = field(default_factory=CodeVersion)
    environment: EnvironmentFingerprint = field(default_factory=EnvironmentFingerprint)
    actor: Actor = field(default_factory=Actor)
    source: str = ""
    recorded_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject metadata that could not be serialised.

        Raises:
            ExperimentSpecError: If the metadata is not canonically serialisable.
        """
        canonical_payload(dict(self.metadata), field="provenance.metadata")

    def fingerprint(self) -> str:
        """Return the digest of this provenance.

        Returns:
            A digest over the producer, the code version and the environment. The
            actor, the source, the timestamp and the metadata are excluded: they
            describe the recording occasion rather than the thing recorded, and two
            records of identical work by two people are the same work.
        """
        return hash_value(
            {
                "producer": self.producer_module,
                "producer_version": self.producer_version,
                "code": self.code_version.fingerprint(),
                "environment": self.environment.fingerprint(),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "producer_module": self.producer_module,
            "producer_version": self.producer_version,
            "code_version": self.code_version.to_dict(),
            "environment": self.environment.to_dict(),
            "actor": self.actor.to_dict(),
            "source": self.source,
            "recorded_at": timestamp_to_text(self.recorded_at),
            "metadata": sorted_mapping(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Provenance:
        """Rebuild a provenance from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed value, including its recorded timestamp - which is
            preserved exactly rather than re-stamped, because a record read back
            was not recorded now.
        """
        return cls(
            producer_module=field_str(payload, "producer_module"),
            producer_version=field_str(payload, "producer_version"),
            code_version=CodeVersion.from_dict(field_mapping(payload, "code_version")),
            environment=EnvironmentFingerprint.from_dict(field_mapping(payload, "environment")),
            actor=Actor.from_dict(field_mapping(payload, "actor")),
            source=field_str(payload, "source"),
            recorded_at=timestamp_from_text(
                field_str(payload, "recorded_at", default=_EPOCH_TEXT),
                field="provenance.recorded_at",
            ),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the provenance as a JSON-ready mapping."""
        return {
            **self.to_dict(),
            "code_version": self.code_version.describe(),
            "environment": self.environment.describe(),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        producer = self.producer_module or "unknown"
        return f"{producer} {self.producer_version or '?'} by {self.actor}"
