"""The manifest, and the research snapshot built around it.

A dataset that cannot answer *"what exact data and transformations produced
you?"* is a dataset no result can rest on. Two artefacts answer it, at two
levels of detail, and both are written by the builder rather than assembled
afterwards by a caller who might forget.

:class:`DatasetManifest` is the **record of the build**: the identity, the
specification, the schema, the source, what the alignment did, the warm-up
account, the split, and the environment the build ran in. It is enough to
rebuild the dataset, and it is what a cache, an experiment record and a report
each embed.

:class:`ResearchSnapshot` is the **record of the meaning**: the manifest, plus
the resolved definitions behind every computed column - each feature's registered
description and each indicator's published metadata, *including its version*.
The distinction matters because a specification names ``rsi`` at period 14 and
that name is not self-explaining: if the convention changes, a manifest alone
would describe a dataset that can no longer be reproduced, while a snapshot
records what "RSI(14)" meant on the day the dataset was built.

**The environment is recorded and excluded from the fingerprint.** The
interpreter and NumPy versions are on both artefacts, because a genuine
numerical difference between two machines has to be traceable; they are outside
the digest, because including them would change a dataset's identity when a
machine is upgraded and break every comparison across the upgrade. This is the
same rule :class:`~aqrp.engine.reproducibility.RunManifest` follows, deliberately
- two artefacts answering the same question differently would leave a reader
deciding which to believe.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.__about__ import __version__
from aqrp.datasets.identity import DATASET_ENGINE_VERSION
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from aqrp.datasets.identity import DatasetIdentity

__all__ = ["DatasetManifest", "ResearchSnapshot"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetManifest:
    """Everything needed to rebuild a dataset, recorded when it was built.

    Attributes:
        identity: The identifiers and digests that pin the dataset down.
        spec: The specification, as a mapping.
        schema: The schema, as a mapping.
        source: The source's identity, as a mapping.
        alignment: What the alignment and the missing-data policy did.
        warmup: The warm-up account.
        split: The resolved split, when one was declared.
        rows: How many rows the built dataset holds.
        created_at: When the build ran, UTC. Recorded and deliberately excluded
            from the fingerprint.
        platform_version: The platform's version.
        engine_version: The dataset engine's version.
        python_version: The interpreter's version.
        numpy_version: NumPy's version.

    Example:
        >>> from aqrp.datasets.identity import DatasetIdentity
        >>> manifest = DatasetManifest(
        ...     identity=DatasetIdentity(
        ...         dataset_id="ds-abc",
        ...         dataset_version="1.0.0+0123456789ab",
        ...         spec_fingerprint="s",
        ...         schema_fingerprint="c",
        ...         source_fingerprint="o",
        ...         content_fingerprint="d",
        ...     ),
        ...     rows=100,
        ... )
        >>> manifest.fingerprint() == manifest.fingerprint()
        True
        >>> "created_at" in manifest.to_dict()
        True
    """

    identity: DatasetIdentity
    spec: dict[str, Any] = field(default_factory=dict)
    schema: dict[str, Any] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)
    alignment: dict[str, Any] = field(default_factory=dict)
    warmup: dict[str, Any] = field(default_factory=dict)
    split: dict[str, Any] | None = None
    rows: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    platform_version: str = __version__
    engine_version: str = DATASET_ENGINE_VERSION
    python_version: str = field(default_factory=platform.python_version)
    numpy_version: str = field(default_factory=lambda: str(np.__version__))

    @property
    def dataset_id(self) -> str:
        """Return the dataset's configuration-derived identifier."""
        return self.identity.dataset_id

    @property
    def dataset_version(self) -> str:
        """Return the build's version."""
        return self.identity.dataset_version

    @property
    def invents_data(self) -> bool:
        """Return whether the build manufactured any value.

        Returns:
            ``True`` when a permitted forward fill produced at least one value.
            Surfaced on the manifest as well as in the alignment report, because
            a manifest is the artefact that travels with a result and this is the
            one property a reader must not have to dig for.
        """
        return bool(self.alignment.get("invents_data", False))

    def to_dict(self) -> dict[str, Any]:
        """Return the manifest as a JSON-serialisable mapping.

        Returns:
            Every field, with the identity expanded.
        """
        return {
            "identity": self.identity.describe(),
            "rows": self.rows,
            "spec": self.spec,
            "schema": self.schema,
            "source": self.source,
            "alignment": self.alignment,
            "warmup": self.warmup,
            "split": self.split,
            "created_at": self.created_at.isoformat(),
            "platform_version": self.platform_version,
            "engine_version": self.engine_version,
            "python_version": self.python_version,
            "numpy_version": self.numpy_version,
        }

    def fingerprint(self) -> str:
        """Return one digest over everything that decides what was built.

        Returns:
            A hex digest over the manifest with the creation time and the
            environment versions removed. Two manifests with one fingerprint
            describe the same build; two with different fingerprints describe
            builds that must not be compared without saying how they differ.
        """
        payload = self.to_dict()
        for volatile in ("created_at", "python_version", "numpy_version"):
            payload.pop(volatile)
        return hash_value(payload)

    def to_json(self, *, indent: int = 2) -> str:
        """Return the manifest as JSON, for storage beside a dataset.

        Args:
            indent: How far to indent; ``0`` produces one line.

        Returns:
            The document.
        """
        return dump_json(self.to_dict(), indent=indent)

    def differences(self, other: DatasetManifest) -> tuple[str, ...]:
        """Return the top-level fields in which two manifests disagree.

        Args:
            other: The manifest to compare against.

        Returns:
            The differing field names, sorted, with the environment and the
            creation time excluded - those differ between any two builds and
            reporting them would bury the difference that matters.
        """
        mine = self.to_dict()
        theirs = other.to_dict()
        for volatile in ("created_at", "python_version", "numpy_version"):
            mine.pop(volatile)
            theirs.pop(volatile)
        return tuple(sorted(key for key in mine if mine[key] != theirs.get(key)))

    def lines(self) -> list[str]:
        """Return the manifest as human-readable lines.

        Returns:
            The identity, the shape, the source and the warnings.
        """
        warning = (
            ["  CONTAINS INVENTED DATA (a permitted forward fill ran)"] if self.invents_data else []
        )
        return [
            f"dataset {self.identity}",
            f"  rows: {self.rows}",
            f"  columns: {self.schema.get('columns', 0)}",
            (
                f"  source: {self.source.get('name', 'unknown')} "
                f"({'pinned' if self.source.get('pinned') else 'unpinned'})"
            ),
            (
                f"  built: {self.created_at.isoformat()} under engine "
                f"{self.engine_version}, platform {self.platform_version}"
            ),
            f"  manifest fingerprint: {self.fingerprint()}",
            *warning,
        ]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchSnapshot:
    """The manifest, plus what every computed column *meant* when it was built.

    Attributes:
        manifest: The record of the build.
        features: One registered description per declared feature.
        indicators: One published metadata block per declared indicator,
            including its convention's version.
        labels: One description per declared label, with its horizon.
        adjustments: The Module 010 preparation applied to each instrument, and
            what it reported.
        notes: Anything a reader would want that the fields do not carry.

    Example:
        >>> from aqrp.datasets.identity import DatasetIdentity
        >>> snapshot = ResearchSnapshot(
        ...     manifest=DatasetManifest(
        ...         identity=DatasetIdentity(
        ...             dataset_id="ds-abc",
        ...             dataset_version="1.0.0+0123456789ab",
        ...             spec_fingerprint="s",
        ...             schema_fingerprint="c",
        ...             source_fingerprint="o",
        ...             content_fingerprint="d",
        ...         )
        ...     ),
        ...     indicators=({"name": "rsi", "version": "1.0.0"},),
        ... )
        >>> snapshot.dataset_id
        'ds-abc'
        >>> snapshot.convention_versions()
        {'rsi': '1.0.0'}
    """

    manifest: DatasetManifest
    features: tuple[dict[str, Any], ...] = ()
    indicators: tuple[dict[str, Any], ...] = ()
    labels: tuple[dict[str, Any], ...] = ()
    adjustments: tuple[dict[str, Any], ...] = ()
    notes: str = ""

    @property
    def dataset_id(self) -> str:
        """Return the dataset's configuration-derived identifier."""
        return self.manifest.dataset_id

    @property
    def dataset_version(self) -> str:
        """Return the build's version."""
        return self.manifest.dataset_version

    def convention_versions(self) -> dict[str, str]:
        """Return the version of every indicator convention the dataset used.

        Returns:
            Indicator name to version, sorted. The mapping that answers "would
            this dataset be the same if I rebuilt it today?" for the one class of
            change no data digest can detect: a convention whose definition moved
            while its name did not.
        """
        return {
            str(entry.get("name", "")): str(entry.get("version", ""))
            for entry in sorted(self.indicators, key=lambda item: str(item.get("name", "")))
            if entry.get("name")
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the snapshot as a JSON-serialisable mapping.

        Returns:
            The manifest and every resolved definition.
        """
        return {
            "manifest": self.manifest.to_dict(),
            "features": list(self.features),
            "indicators": list(self.indicators),
            "labels": list(self.labels),
            "adjustments": list(self.adjustments),
            "convention_versions": self.convention_versions(),
            "notes": self.notes,
        }

    def fingerprint(self) -> str:
        """Return one digest over the manifest and every definition.

        Returns:
            A hex digest. Differs from the manifest's whenever a *definition*
            changed while the specification did not - which is precisely the
            change the snapshot exists to make visible.
        """
        payload = self.to_dict()
        payload["manifest"] = self.manifest.fingerprint()
        return hash_value(payload)

    def to_json(self, *, indent: int = 2) -> str:
        """Return the snapshot as JSON, for storage beside an experiment.

        Args:
            indent: How far to indent; ``0`` produces one line.

        Returns:
            The document.
        """
        return dump_json(self.to_dict(), indent=indent)

    def lines(self) -> list[str]:
        """Return the snapshot as human-readable lines.

        Returns:
            The manifest's lines, then the conventions and their versions.
        """
        conventions = [
            f"  convention {name} {version}" for name, version in self.convention_versions().items()
        ]
        return [
            *self.manifest.lines(),
            f"  snapshot fingerprint: {self.fingerprint()}",
            (
                f"  definitions: {len(self.features)} feature(s), "
                f"{len(self.indicators)} indicator(s), {len(self.labels)} label(s)"
            ),
            *conventions,
        ]
