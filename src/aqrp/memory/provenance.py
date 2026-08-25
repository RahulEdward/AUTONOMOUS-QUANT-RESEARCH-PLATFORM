"""How a memory got here, or an explicit statement that nobody knows.

:class:`MemoryProvenance` is the answer to *why is this in the store?* It names the
origin, the sources it was read from, the memories it was derived from, the actor
who recorded it, and any transformations that were declared along the way.

**Four refusals make the record trustworthy**, and each corresponds to a way a
provenance record can lie while looking complete:

*A derived memory detached from its sources.* ``DERIVED`` with nothing in
``derived_from``, ``sources`` or ``references`` is refused at construction - before
it has an identifier and before anything has cited it. §10 requires every derived
memory to reference its source memories, and a memory whose derivation was lost is
one nobody can check.

*A consolidated memory naming no source memories.* ``CONSOLIDATED`` is this
module's own lifecycle origin: it means an explicit consolidation produced this
record. One that names nothing has erased the only thing that made it a
consolidation rather than a new claim.

*An imported memory naming no source.* ``IMPORTED`` with no source is a memory
that came from outside with no way back.

*A half-populated ``UNKNOWN``.* ``UNKNOWN`` is a legitimate and frequently correct
answer, and :meth:`MemoryProvenance.unknown` is how it is given. One carrying
sources, references or derivations is a guess wearing the label for absence, and it
is worse than either honest alternative because it reads as though somebody
checked.

**Provenance is never invented.** Nothing here infers an origin from a timestamp, a
name, a shared fingerprint or the fact that two memories were stored in one call.
Where the origin is not known, the record says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import ActorKind, ProvenanceOrigin
from aqrp.memory.errors import MemoryProvenanceError, MemorySpecError
from aqrp.memory.identity import canonical_payload, provenance_identity
from aqrp.memory.serialization import (
    check_known_keys,
    field_mapping,
    field_str,
    read_schema_version,
    sorted_mapping,
    sorted_tuple,
    stamp,
)
from aqrp.memory.source import MemoryReference, MemorySource

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["MemoryProvenance"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryProvenance:
    """Where one memory came from, or an explicit ``UNKNOWN``.

    Attributes:
        origin: How the memory came to be recorded.
        sources: What was read or observed to produce it.
        references: External citations attached to the origin itself, as distinct
            from the references the version carries about its subject.
        derived_from: The ``mv-`` identifiers of the memories this was produced
            from. Required for ``DERIVED`` and ``CONSOLIDATED``.
        episode_id: The episode the memory was recorded during, where there was
            one.
        session_id: The session it was recorded in, as an opaque string.
        run_id: The run it was recorded during, as an opaque string.
        transformations: What the caller declared was done between the sources and
            the memory, in the order it was declared. Text, never executed, never
            interpreted.
        actor: Who or what recorded it.
        actor_kind: What sort of thing the actor is.
        metadata: Structured metadata. Not in the identity.

    Raises:
        MemoryProvenanceError: If the origin is not supported by what is named.

    Example:
        >>> from aqrp.memory.enums import SourceKind
        >>> provenance = MemoryProvenance(
        ...     origin=ProvenanceOrigin.RECORDED,
        ...     sources=(MemorySource(kind=SourceKind.RESEARCH_RUN, reference_id="rr-1"),),
        ...     actor="rk",
        ...     actor_kind=ActorKind.HUMAN,
        ... )
        >>> provenance.fingerprint.startswith("mp-")
        True
        >>> provenance.is_traceable
        True
        >>> MemoryProvenance.unknown().is_traceable
        False
    """

    origin: ProvenanceOrigin = ProvenanceOrigin.UNKNOWN
    sources: tuple[MemorySource, ...] = ()
    references: tuple[MemoryReference, ...] = ()
    derived_from: tuple[str, ...] = ()
    episode_id: str = ""
    session_id: str = ""
    run_id: str = ""
    transformations: tuple[str, ...] = ()
    actor: str = ""
    actor_kind: ActorKind = ActorKind.UNKNOWN
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a provenance record that cannot be true.

        Raises:
            MemoryProvenanceError: If the origin is not supported by what the
                record names.
            MemorySpecError: If the metadata is not canonically serialisable.
        """
        object.__setattr__(self, "derived_from", sorted_tuple(self.derived_from))
        canonical_payload(dict(self.metadata), field="provenance.metadata")
        self._check_origin_is_supported()

    def _check_origin_is_supported(self) -> None:
        """Refuse an origin the record does not support.

        Raises:
            MemoryProvenanceError: For a ``DERIVED`` or ``CONSOLIDATED`` record
                naming nothing it came from, an ``IMPORTED`` record naming no
                source, or an ``UNKNOWN`` record carrying content.
        """
        if self.origin in {ProvenanceOrigin.DERIVED, ProvenanceOrigin.CONSOLIDATED}:
            if self.derived_from or self.sources:
                return
            message = (
                "a derived memory names what it was derived from; a derivation "
                "detached from its sources is a claim with no origin"
            )
            raise MemoryProvenanceError(
                message,
                context={"origin": self.origin.value, "populated": self._populated_fields()},
            )
        if self.origin is ProvenanceOrigin.IMPORTED and not self.sources:
            message = "an imported memory names the source it was imported from"
            raise MemoryProvenanceError(
                message,
                context={"origin": self.origin.value, "populated": self._populated_fields()},
            )
        if self.origin is ProvenanceOrigin.UNKNOWN and self._carries_content():
            message = (
                "an unknown provenance carries nothing; a half-populated one is a "
                "guess wearing the label for absence"
            )
            raise MemoryProvenanceError(
                message,
                context={"origin": self.origin.value, "populated": self._populated_fields()},
            )

    def _carries_content(self) -> bool:
        """Return whether this record asserts anything about where the memory came from.

        Returns:
            Whether any origin-bearing field is populated. ``actor`` and
            ``metadata`` are deliberately excluded: recording that a named process
            wrote down a memory whose origin nobody knows is honest, and it is
            frequently the only thing anybody can say.
        """
        return bool(
            self.sources
            or self.references
            or self.derived_from
            or self.transformations
            or self.episode_id
            or self.session_id
            or self.run_id
        )

    def _populated_fields(self) -> list[str]:
        """Return the names of the fields that carry something.

        Returns:
            The sorted field names, for the error context, so a caller reading a
            refusal can see what the record actually held.
        """
        populated = {
            "sources": bool(self.sources),
            "references": bool(self.references),
            "derived_from": bool(self.derived_from),
            "transformations": bool(self.transformations),
            "episode_id": bool(self.episode_id),
            "session_id": bool(self.session_id),
            "run_id": bool(self.run_id),
            "actor": bool(self.actor),
        }
        return sorted(name for name, present in populated.items() if present)

    @classmethod
    def unknown(cls, *, actor: str = "", detail: str = "") -> MemoryProvenance:
        """Return the supported way to say the origin is not known.

        Args:
            actor: Who recorded the memory, where that much is known.
            detail: A note about why the origin was lost, stored as metadata.

        Returns:
            An ``UNKNOWN`` provenance carrying nothing but what was passed. The
            default everywhere provenance is optional, so that a memory recorded
            without one says *nobody knows* rather than implying an origin nobody
            asserted.

        Example:
            >>> MemoryProvenance.unknown(actor="import-2019").origin
            <ProvenanceOrigin.UNKNOWN: 'unknown'>
        """
        return cls(
            origin=ProvenanceOrigin.UNKNOWN,
            actor=actor,
            metadata={"detail": detail} if detail else {},
        )

    @classmethod
    def consolidated_from(
        cls,
        version_ids: Iterable[str],
        *,
        actor: str = "",
        actor_kind: ActorKind = ActorKind.SYSTEM,
        transformations: Sequence[str] = (),
    ) -> MemoryProvenance:
        """Return the provenance an explicit consolidation produces.

        Args:
            version_ids: The memories the consolidation drew on.
            actor: Who or what performed it.
            actor_kind: What sort of thing that was.
            transformations: What was declared to have been done.

        Returns:
            A ``CONSOLIDATED`` provenance naming every source memory.

        Raises:
            MemoryProvenanceError: If no source memories were named. §10 requires
                every derived memory to reference its sources, and this is the
                constructor that makes it impossible to forget.

        Example:
            >>> MemoryProvenance.consolidated_from(["mv-a", "mv-b"]).derived_from
            ('mv-a', 'mv-b')
        """
        return cls(
            origin=ProvenanceOrigin.CONSOLIDATED,
            derived_from=tuple(version_ids),
            actor=actor,
            actor_kind=actor_kind,
            transformations=tuple(transformations),
        )

    @property
    def is_traceable(self) -> bool:
        """Return whether the record says anything a reader could follow.

        Returns:
            ``True`` when the origin is not ``UNKNOWN`` and something is named.
            Deliberately not a score and deliberately not a quality: a traceable
            provenance can still point at a run nobody kept, and this module cannot
            tell the difference.

        Example:
            >>> MemoryProvenance.unknown().is_traceable
            False
        """
        return self.origin is not ProvenanceOrigin.UNKNOWN and self._carries_content()

    @property
    def source_ids(self) -> tuple[str, ...]:
        """Return every source identifier, sorted."""
        return sorted_tuple(source.source_id for source in self.sources)

    @property
    def reference_ids(self) -> tuple[str, ...]:
        """Return every reference identifier, sorted."""
        return sorted_tuple(reference.reference_id for reference in self.references)

    @property
    def source_reference_ids(self) -> tuple[str, ...]:
        """Return the identifiers the sources point at, sorted.

        Returns:
            The opaque identifiers - dataset, run, experiment, knowledge - that
            the sources name. What a filter searches when a caller asks which
            memories came from a particular run.
        """
        return sorted_tuple(source.reference_id for source in self.sources)

    def with_transformation(self, step: str) -> MemoryProvenance:
        """Return a copy with one more declared transformation.

        Args:
            step: What was done, as text. Stored verbatim, never executed, never
                interpreted.

        Returns:
            A new provenance record. The original is untouched, and the new one has
            a different fingerprint - which means the version built on it is a
            different version, which is correct: a memory that went through one more
            step is a different memory.

        Raises:
            MemorySpecError: If the step is blank.

        Example:
            >>> base = MemoryProvenance.consolidated_from(["mv-a"])
            >>> base.with_transformation("de-duplicated by hand").transformations
            ('de-duplicated by hand',)

            An ``UNKNOWN`` provenance refuses one, which is the rule doing its job
            rather than an inconvenience: declaring what was done to a memory is
            saying something about where it came from, and ``UNKNOWN`` means nothing
            is known.

            >>> MemoryProvenance.unknown().with_transformation("re-read by hand")
            Traceback (most recent call last):
            ...
            aqrp.memory.errors.MemoryProvenanceError: an unknown provenance carries nothing...
        """
        stripped = step.strip()
        if not stripped:
            message = "a declared transformation says what was done"
            raise MemorySpecError(message, context={"step": step})
        return MemoryProvenance(
            origin=self.origin,
            sources=self.sources,
            references=self.references,
            derived_from=self.derived_from,
            episode_id=self.episode_id,
            session_id=self.session_id,
            run_id=self.run_id,
            transformations=(*self.transformations, stripped),
            actor=self.actor,
            actor_kind=self.actor_kind,
            metadata=self.metadata,
        )

    def _identity_payload(self) -> dict[str, Any]:
        """Return the canonical mapping the fingerprint is derived from.

        Returns:
            The origin and everything it names. Metadata is excluded: it annotates
            the record and is not what the record *is*.
        """
        return {
            "origin": self.origin.value,
            "sources": [source.source_id for source in self.sources],
            "references": [reference.reference_id for reference in self.references],
            "derived_from": list(self.derived_from),
            "episode": self.episode_id,
            "session": self.session_id,
            "run": self.run_id,
            "transformations": list(self.transformations),
            "actor": self.actor,
            "actor_kind": self.actor_kind.value,
        }

    @property
    def fingerprint(self) -> str:
        """Return the identifier of this provenance record.

        Returns:
            The identifier under the ``mp-`` prefix. Folded into every version
            identity, which is how "a memory recorded from a different run is a
            different memory" is enforced rather than asked for.
        """
        return provenance_identity(self._identity_payload())

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "origin": self.origin.value,
                "sources": [source.to_dict() for source in self.sources],
                "references": [reference.to_dict() for reference in self.references],
                "derived_from": list(self.derived_from),
                "episode_id": self.episode_id,
                "session_id": self.session_id,
                "run_id": self.run_id,
                "transformations": list(self.transformations),
                "actor": self.actor,
                "actor_kind": self.actor_kind.value,
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryProvenance:
        """Rebuild a provenance record from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed record.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or a vocabulary value is not a member.
            MemoryProvenanceError: If the stored record does not support its own
                origin - which is a corrupted document rather than a caller's
                mistake, and is refused for the same reason either way.

        Example:
            >>> provenance = MemoryProvenance.unknown(actor="rk")
            >>> MemoryProvenance.from_dict(provenance.to_dict()) == provenance
            True
        """
        read_schema_version(payload, record="provenance")
        check_known_keys(
            payload,
            known=[
                "origin",
                "sources",
                "references",
                "derived_from",
                "episode_id",
                "session_id",
                "run_id",
                "transformations",
                "actor",
                "actor_kind",
                "metadata",
            ],
            record="provenance",
        )
        return cls(
            origin=_read_origin(payload),
            sources=tuple(MemorySource.from_dict(entry) for entry in _entries(payload, "sources")),
            references=tuple(
                MemoryReference.from_dict(entry) for entry in _entries(payload, "references")
            ),
            derived_from=tuple(str(item) for item in payload.get("derived_from") or ()),
            episode_id=field_str(payload, "episode_id"),
            session_id=field_str(payload, "session_id"),
            run_id=field_str(payload, "run_id"),
            transformations=tuple(str(item) for item in payload.get("transformations") or ()),
            actor=field_str(payload, "actor"),
            actor_kind=_read_actor_kind(payload),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping, fingerprint included."""
        return {
            **self.to_dict(),
            "fingerprint": self.fingerprint,
            "is_traceable": self.is_traceable,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.origin is ProvenanceOrigin.UNKNOWN:
            return "provenance unknown"
        named = len(self.sources) + len(self.derived_from)
        return f"{self.origin.value} from {named} named source(s)"


def _read_origin(payload: Mapping[str, Any]) -> ProvenanceOrigin:
    """Return the stored origin, refusing one outside the vocabulary.

    Args:
        payload: The stored document.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, "origin")
    try:
        return ProvenanceOrigin(raw)
    except ValueError as exc:
        message = "stored provenance origin is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={"value": raw, "known": [member.value for member in ProvenanceOrigin]},
            cause=exc,
        ) from exc


def _read_actor_kind(payload: Mapping[str, Any]) -> ActorKind:
    """Return the stored actor kind, refusing one outside the vocabulary.

    Args:
        payload: The stored document.

    Returns:
        The member.

    Raises:
        MemorySpecError: If the value is not a member.
    """
    raw = field_str(payload, "actor_kind", default=ActorKind.UNKNOWN.value)
    try:
        return ActorKind(raw)
    except ValueError as exc:
        message = "stored actor kind is not a member of the vocabulary"
        raise MemorySpecError(
            message,
            context={"value": raw, "known": [member.value for member in ActorKind]},
            cause=exc,
        ) from exc


def _entries(payload: Mapping[str, Any], key: str) -> Sequence[Mapping[str, Any]]:
    """Return a stored sequence of documents, refusing anything else.

    Args:
        payload: The stored document.
        key: The field holding the sequence.

    Returns:
        The entries.

    Raises:
        MemorySpecError: If an entry is not a mapping.
    """
    collected: list[Mapping[str, Any]] = []
    for entry in payload.get(key) or ():
        if not isinstance(entry, dict):
            message = "a stored provenance entry is not a JSON object"
            raise MemorySpecError(message, context={"field": key, "type": type(entry).__name__})
        collected.append(entry)
    return collected
