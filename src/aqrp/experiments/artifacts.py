"""Immutable outputs, and the append-only register that holds them.

An artefact is any output a research module produced and somebody may need to
quote: a dataset manifest, a validation report, a backtest result, a performance
table, a robustness report, an optimisation record, a configuration snapshot, a
note, a log.

**Content is a payload, and the artefact carries its digest.** The registry stores
the canonical JSON content the caller handed it and the digest of that content
side by side, so verification can ask the only question that matters - *is this
still what it said it was?* - without the producing module being installed, or
even existing any more.

**Identical content is one artefact.** Recording the same backtest result twice
under the same type, schema, producer and parents produces one identifier and one
stored record. That is what makes "have we already measured this?" answerable, and
it is why the identity is derived rather than assigned.

**Content alone is not the identity.** The same table of numbers emitted by a
backtest and by a robustness pass means two different things, so the producer is
inside the identity. An archive that merged them would report one measurement
where two were taken, and a trial count built from it would be wrong in the
direction that flatters.

**An artefact is never edited.** :class:`ArtifactRegistry` refuses to replace an
identifier's content, and there is no method that would. A corrected output is a
new artefact whose lineage names the one it supersedes; the wrong one stays in the
archive, which is the only arrangement in which a reader can see that a correction
happened.

**Large content stays outside.** An artefact whose real payload is gigabytes is
recorded as a reference - a path, a URI, a store key - together with the digest of
that reference *and* whatever fingerprint the producing module computed over the
bytes. The registry never opens it. This module records; it does not fetch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.experiments.enums import ArtifactType
from aqrp.experiments.errors import DuplicateRecordError, ExperimentSpecError, RecordNotFoundError
from aqrp.experiments.identity import (
    RECORD_SCHEMA_VERSION,
    artifact_identity,
    canonical_payload,
    content_digest,
)
from aqrp.experiments.provenance import Provenance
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
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

__all__ = ["ArtifactRecord", "ArtifactRegistry"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactRecord:
    """One immutable recorded output.

    Build one with :meth:`create`, which derives the digest and the identifier from
    the content. The constructor is available for reconstruction and does not
    compute anything - it stores exactly the identifier and digest it was given,
    so that a record read back from disk is reported by verification rather than
    silently re-derived into agreement with itself.

    Attributes:
        artifact_id: The derived ``af-`` identifier.
        artifact_type: The closed-vocabulary kind.
        schema_version: The version of the shape ``content`` is in - the producing
            module's schema, not this module's.
        content: The canonical payload. May be a reference rather than the whole
            output; see this module's docstring.
        content_digest: The digest of ``content``.
        producer_module: Which module produced it, as a name. Never an import.
        producer_version: That module's version.
        parent_artifact_ids: The artefacts it was derived from.
        provenance: Where it came from.
        metadata: Structured metadata. Outside the identity.
        tags: Labels. Outside the identity, and never derived from the content -
            see :mod:`aqrp.experiments.tags`.

    Example:
        >>> record = ArtifactRecord.create(
        ...     artifact_type=ArtifactType.BACKTEST_RESULT,
        ...     content={"final_equity": 101_250.0},
        ...     producer_module="engine",
        ...     producer_version="1.0.0",
        ... )
        >>> record.artifact_id.startswith("af-")
        True
        >>> record.verify_digest()
        True
    """

    artifact_id: str
    artifact_type: ArtifactType
    schema_version: str
    content: Mapping[str, Any]
    content_digest: str
    producer_module: str = ""
    producer_version: str = ""
    parent_artifact_ids: tuple[str, ...] = ()
    provenance: Provenance = field(default_factory=Provenance)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()

    @classmethod
    def create(  # noqa: PLR0913 - each argument is one independent field of the record
        cls,
        *,
        artifact_type: ArtifactType,
        content: Mapping[str, Any],
        producer_module: str = "",
        producer_version: str = "",
        schema_version: str = RECORD_SCHEMA_VERSION,
        parent_artifact_ids: Sequence[str] = (),
        provenance: Provenance | None = None,
        metadata: Mapping[str, Any] | None = None,
        tags: Sequence[str] = (),
    ) -> ArtifactRecord:
        """Derive an artefact's digest and identifier from its content.

        Args:
            artifact_type: The kind.
            content: The canonical payload.
            producer_module: The producing module's name.
            producer_version: Its version.
            schema_version: The shape ``content`` is in.
            parent_artifact_ids: What it was derived from.
            provenance: Where it came from.
            metadata: Structured metadata.
            tags: Labels.

        Returns:
            The artefact, with its identity computed.

        Raises:
            ExperimentSpecError: If the content or metadata is not canonically
                serialisable.
        """
        payload = sorted_mapping(canonical_payload(dict(content), field="content"))
        digest = content_digest(payload)
        parents = sorted_tuple(parent_artifact_ids)
        return cls(
            artifact_id=artifact_identity(
                artifact_type=artifact_type.value,
                schema_version=schema_version,
                digest=digest,
                producer_module=producer_module,
                producer_version=producer_version,
                parent_artifact_ids=parents,
            ),
            artifact_type=artifact_type,
            schema_version=schema_version,
            content=payload,
            content_digest=digest,
            producer_module=producer_module,
            producer_version=producer_version,
            parent_artifact_ids=parents,
            provenance=provenance or Provenance(),
            metadata=sorted_mapping(canonical_payload(dict(metadata or {}), field="metadata")),
            tags=sorted_tuple(tags),
        )

    # -- verification -----------------------------------------------------

    def verify_digest(self) -> bool:
        """Return whether the stored digest is the digest of the stored content.

        Returns:
            ``True`` when they agree. A ``False`` here means the record was
            modified after it was written, and nothing in this module repairs it.
        """
        return self.content_digest == content_digest(dict(self.content))

    def verify_identity(self) -> bool:
        """Return whether the stored identifier is the one this content derives.

        Returns:
            ``True`` when they agree. A ``False`` means the identifier was
            assigned rather than derived, which makes every lookup that found this
            record by identity a lookup that found the wrong thing.
        """
        return self.artifact_id == artifact_identity(
            artifact_type=self.artifact_type.value,
            schema_version=self.schema_version,
            digest=self.content_digest,
            producer_module=self.producer_module,
            producer_version=self.producer_version,
            parent_artifact_ids=self.parent_artifact_ids,
        )

    def fingerprint(self) -> str:
        """Return the digest of this artefact record.

        Returns:
            A digest over the identity, the type, the schema, the content digest,
            the producer and the parents. The provenance timestamp, the tags and
            the metadata are excluded: two people recording the same output on
            different days recorded the same output.
        """
        return hash_value(
            {
                "id": self.artifact_id,
                "type": self.artifact_type.value,
                "schema": self.schema_version,
                "digest": self.content_digest,
                "producer": self.producer_module,
                "producer_version": self.producer_version,
                "parents": list(self.parent_artifact_ids),
            }
        )

    # -- serialisation ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "artifact_id": self.artifact_id,
                "artifact_type": self.artifact_type.value,
                "content_schema_version": self.schema_version,
                "content": sorted_mapping(self.content),
                "content_digest": self.content_digest,
                "producer_module": self.producer_module,
                "producer_version": self.producer_version,
                "parent_artifact_ids": list(self.parent_artifact_ids),
                "provenance": self.provenance.to_dict(),
                "metadata": sorted_mapping(self.metadata),
                "tags": list(self.tags),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ArtifactRecord:
        """Rebuild an artefact from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed artefact, carrying exactly the identifier and digest
            that were stored - not recomputed ones. Verification is a separate,
            explicit step for precisely this reason.

        Raises:
            ExperimentSpecError: If the schema version is unknown or the type is
                not a member of the vocabulary.
        """
        read_schema_version(payload, record="artifact")
        raw_type = field_str(payload, "artifact_type")
        try:
            artifact_type = ArtifactType(raw_type)
        except ValueError as exc:
            message = "stored artefact type is not a member of the vocabulary"
            raise ExperimentSpecError(
                message,
                context={"value": raw_type, "known": [item.value for item in ArtifactType]},
                cause=exc,
            ) from exc
        return cls(
            artifact_id=field_str(payload, "artifact_id"),
            artifact_type=artifact_type,
            schema_version=field_str(payload, "content_schema_version"),
            content=field_mapping(payload, "content"),
            content_digest=field_str(payload, "content_digest"),
            producer_module=field_str(payload, "producer_module"),
            producer_version=field_str(payload, "producer_version"),
            parent_artifact_ids=field_tuple(payload, "parent_artifact_ids"),
            provenance=Provenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
            tags=field_tuple(payload, "tags"),
        )

    def describe(self, *, content: bool = True) -> dict[str, Any]:
        """Return the artefact as a JSON-ready mapping.

        Args:
            content: Whether to include the payload. A listing of four hundred
                artefacts sets this ``False``; the digest is always present, so a
                document without the content still identifies it exactly.

        Returns:
            The rendered artefact.
        """
        rendered = {
            **self.to_dict(),
            "provenance": self.provenance.describe(),
            "digest_verified": self.verify_digest(),
            "identity_verified": self.verify_identity(),
            "fingerprint": self.fingerprint(),
        }
        if not content:
            rendered.pop("content")
            rendered["content_omitted"] = True
        return rendered

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the artefact as a canonical JSON document."""
        return dump_json(self.to_dict(), indent=indent)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        producer = self.producer_module or "unknown"
        return f"{self.artifact_id} {self.artifact_type.value} from {producer}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ArtifactRecord(artifact_id={self.artifact_id!r}, "
            f"artifact_type={self.artifact_type.value!r}, "
            f"content_digest={self.content_digest!r})"
        )


class ArtifactRegistry:
    """An append-only register of artefacts, keyed by derived identity.

    Not a cache and not a store: a *register*. It accepts records, refuses to
    change one, and hands them back. Persistence is a
    :class:`~aqrp.experiments.storage.RecordStore` concern, and a store owns one of
    these.

    Example:
        >>> registry = ArtifactRegistry()
        >>> record = ArtifactRecord.create(
        ...     artifact_type=ArtifactType.LOG, content={"line": "started"}
        ... )
        >>> registry.register(record) is record
        True
        >>> registry.register(record) is record  # idempotent: same content, same identity
        True
        >>> len(registry)
        1
    """

    __slots__ = ("_by_digest", "_records")

    def __init__(self, records: Iterable[ArtifactRecord] = ()) -> None:
        """Build a register, optionally pre-loaded.

        Args:
            records: Artefacts to admit immediately, in order.

        Raises:
            DuplicateRecordError: If two records share an identifier and differ.
        """
        self._records: dict[str, ArtifactRecord] = {}
        self._by_digest: dict[str, list[str]] = {}
        for record in records:
            self.register(record)

    def register(self, record: ArtifactRecord) -> ArtifactRecord:
        """Admit an artefact.

        Args:
            record: The artefact to record.

        Returns:
            The stored artefact. Registering identical content under an identifier
            already held is a no-op that returns what is already there - identity
            is derived from content, so the two are the same artefact by
            construction.

        Raises:
            DuplicateRecordError: If the identifier is held by an artefact with
                different content. This is either a digest collision or, far more
                likely, an identifier that was assigned instead of derived.
        """
        existing = self._records.get(record.artifact_id)
        if existing is not None:
            if existing.fingerprint() != record.fingerprint():
                message = "artefact identifier is already held by different content"
                raise DuplicateRecordError(
                    message,
                    context={
                        "artifact_id": record.artifact_id,
                        "stored_digest": existing.content_digest,
                        "incoming_digest": record.content_digest,
                    },
                )
            return existing
        self._records[record.artifact_id] = record
        self._by_digest.setdefault(record.content_digest, []).append(record.artifact_id)
        return record

    def get(self, artifact_id: str) -> ArtifactRecord:
        """Return one artefact.

        Args:
            artifact_id: The identifier.

        Returns:
            The stored artefact.

        Raises:
            RecordNotFoundError: If nothing is held under that identifier.
        """
        record = self._records.get(artifact_id)
        if record is None:
            message = "no artefact is recorded under that identifier"
            raise RecordNotFoundError(message, context={"artifact_id": artifact_id})
        return record

    def contains(self, artifact_id: str) -> bool:
        """Return whether an identifier is held."""
        return artifact_id in self._records

    def list(
        self,
        *,
        artifact_type: ArtifactType | None = None,
        producer_module: str | None = None,
        tag: str | None = None,
    ) -> tuple[ArtifactRecord, ...]:
        """Return the artefacts matching every supplied filter.

        Args:
            artifact_type: Restrict to one kind.
            producer_module: Restrict to one producing module.
            tag: Restrict to artefacts carrying this label.

        Returns:
            The matches, ordered by identifier so that two processes listing the
            same register produce the same sequence. Insertion order is
            deliberately not used: it depends on what the process happened to do
            first, which is exactly the kind of dependency an archive must not
            have.
        """
        matches = [
            record
            for record in self._records.values()
            if (artifact_type is None or record.artifact_type is artifact_type)
            and (producer_module is None or record.producer_module == producer_module)
            and (tag is None or tag in record.tags)
        ]
        return tuple(sorted(matches, key=lambda item: item.artifact_id))

    def find_by_digest(self, digest: str) -> tuple[ArtifactRecord, ...]:
        """Return every artefact whose content has this digest.

        Args:
            digest: The content digest.

        Returns:
            The matches, ordered by identifier. More than one is normal and
            informative: it means the same content was recorded by two producers,
            which is the shape a duplicated measurement takes.
        """
        return tuple(
            sorted(
                (self._records[item] for item in self._by_digest.get(digest, ())),
                key=lambda item: item.artifact_id,
            )
        )

    def fingerprint(self) -> str:
        """Return the digest of the whole register.

        Returns:
            A digest over every artefact's fingerprint in identifier order. Two
            registers holding the same artefacts fingerprint alike whatever order
            they were filled in.
        """
        return hash_value([record.fingerprint() for record in self.list()])

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of the register."""
        counts: dict[str, int] = {}
        for record in self._records.values():
            counts[record.artifact_type.value] = counts.get(record.artifact_type.value, 0) + 1
        return {
            "count": len(self._records),
            "counts_by_type": dict(sorted(counts.items())),
            "fingerprint": self.fingerprint(),
        }

    def __len__(self) -> int:
        """Return how many artefacts are held."""
        return len(self._records)

    def __iter__(self) -> Iterator[ArtifactRecord]:
        """Iterate the artefacts in identifier order."""
        return iter(self.list())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ArtifactRegistry(count={len(self._records)})"
