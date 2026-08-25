"""Where knowledge came from, stated explicitly and never guessed.

§4 of this module's contract asks that every stored item answer eight questions,
and :class:`KnowledgeProvenance` is those eight questions turned into fields:

===============================================  ==================================
Question                                         Field
===============================================  ==================================
Where did this information come from?            ``sources``
Which artefact or result produced it?             ``artifact_ids``
Which dataset and version were involved?          ``dataset_id``, ``dataset_version``
Which experiment or research run produced it?     ``experiment_id``, ``run_id``
Which model and version, where applicable?        ``model_id``, ``model_version``
Which source or reference supports it?            ``references``
What transformations occurred?                    ``transformations``
Is it original, derived, imported or manual?      ``origin``
===============================================  ==================================

**Three rules make the record trustworthy, and all three are refusals.**

*Derived knowledge may not be detached from its source.* A provenance whose origin
is ``DERIVED`` must name at least one thing it was derived from - a parent version,
a source or an artefact. §4 says never silently detach derived knowledge from its
source, and the only way to keep that promise is to refuse the object at
construction, before it has an identifier and before anything has cited it.

*Absence is said, not implied.* ``ProvenanceOrigin.UNKNOWN`` is a legitimate and
frequently correct answer, and :meth:`KnowledgeProvenance.unknown` is how it is
given. But an ``UNKNOWN`` carrying sources, artefacts or half a chain is refused:
that is a guess wearing the label for absence, and it is worse than either honest
alternative because it reads as though somebody checked.

*Provenance is never invented.* Nothing in this file infers an origin from a
timestamp, a name, a shared fingerprint or the fact that two items were stored in
the same call. An inferred edge is indistinguishable in the archive from a stated
one, and an archive that cannot tell them apart cannot be audited.

**The chain is the ladder §4 draws.** ``SOURCE`` to ``ARTIFACT`` to ``OBSERVATION``
to ``FINDING`` to ``KNOWLEDGE_ITEM``, recorded as an ordered tuple of
:class:`ProvenanceLink`. It is checked to be non-descending: repeats are fine,
because two artefacts can contribute at the same rung, but a chain that runs
backwards describes a derivation that did not happen and would still look
perfectly ordinary in a listing. A chain is optional - plenty of knowledge is one
step from its source - and where one is given it is the caller's account of how the
claim was reached, not this module's reconstruction of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import ProvenanceOrigin, ProvenanceStage
from aqrp.knowledge.errors import KnowledgeSpecError, ProvenanceError
from aqrp.knowledge.identity import canonical_payload, provenance_identity
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    read_schema_version,
    require_text,
    sorted_mapping,
    sorted_tuple,
    stamp,
)
from aqrp.knowledge.source import KnowledgeReference, KnowledgeSource

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["KnowledgeProvenance", "ProvenanceLink"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProvenanceLink:
    """One rung of a derivation chain.

    Attributes:
        stage: Which rung of §4's ladder this is.
        reference_id: What occupies it - a source identifier, an artefact
            identifier, a version identifier. Opaque and never parsed. Required.
        detail: What happened at this rung, in the recording researcher's words.

    Raises:
        KnowledgeSpecError: If the identifier is blank.

    Example:
        >>> link = ProvenanceLink(stage=ProvenanceStage.ARTIFACT, reference_id="af-3")
        >>> str(link)
        'artifact:af-3'
    """

    stage: ProvenanceStage
    reference_id: str
    detail: str = ""

    def __post_init__(self) -> None:
        """Refuse a rung that names nothing.

        Raises:
            KnowledgeSpecError: If the identifier is blank.
        """
        object.__setattr__(
            self,
            "reference_id",
            require_text(self.reference_id, field="reference_id", subject="a provenance link"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "stage": self.stage.value,
            "reference_id": self.reference_id,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ProvenanceLink:
        """Rebuild a link from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed link.

        Raises:
            KnowledgeSpecError: If the stage is not a member of the vocabulary.
        """
        raw = field_str(payload, "stage")
        try:
            stage = ProvenanceStage(raw)
        except ValueError as exc:
            message = "stored provenance stage is not a member of the vocabulary"
            raise KnowledgeSpecError(
                message,
                context={"value": raw, "known": [item.value for item in ProvenanceStage]},
                cause=exc,
            ) from exc
        return cls(
            stage=stage,
            reference_id=field_str(payload, "reference_id"),
            detail=field_str(payload, "detail"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.stage.value}:{self.reference_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeProvenance:
    """The complete account of where one piece of knowledge came from.

    Attributes:
        origin: Whether the knowledge is original, derived, imported, manual or of
            unknown origin.
        sources: Places inside the platform it came from.
        references: Citations of things outside it.
        artifact_ids: Recorded outputs that carry it. Order-independent.
        derived_from: Version identifiers this was computed from.
            Order-independent.
        dataset_id: The dataset it concerns, where there is one.
        dataset_version: That dataset's version. §4 asks which dataset *version*
            was involved, and this is the field that answers it.
        experiment_id: The experiment it came out of.
        experiment_version: That experiment's specification.
        run_id: The run - a research run or an experiment run - that produced it.
        model_id: The model, where one was involved.
        model_version: That model's version or fit identity.
        transformations: What was done to the information on its way here, in the
            order it was done. Free-form strings, stated by the caller: this module
            has no way to observe a transformation and does not pretend to infer
            one.
        author: Who or what asserted this provenance.
        metadata: Structured metadata. Not in the identity.
        chain: The ordered ladder from source to knowledge item, where the caller
            recorded one.

    Raises:
        ProvenanceError: If the origin and the content contradict each other, or
            if the chain runs backwards.
        KnowledgeSpecError: If the metadata is not canonically serialisable.

    Example:
        >>> unknown = KnowledgeProvenance.unknown()
        >>> unknown.origin
        <ProvenanceOrigin.UNKNOWN: 'unknown'>
        >>> unknown.is_traceable
        False
        >>> traced = KnowledgeProvenance(
        ...     origin=ProvenanceOrigin.ORIGINAL,
        ...     artifact_ids=("af-1",),
        ...     dataset_id="ds-7",
        ...     dataset_version="3",
        ... )
        >>> traced.is_traceable
        True
    """

    origin: ProvenanceOrigin = ProvenanceOrigin.UNKNOWN
    sources: tuple[KnowledgeSource, ...] = ()
    references: tuple[KnowledgeReference, ...] = ()
    artifact_ids: tuple[str, ...] = ()
    derived_from: tuple[str, ...] = ()
    dataset_id: str = ""
    dataset_version: str = ""
    experiment_id: str = ""
    experiment_version: str = ""
    run_id: str = ""
    model_id: str = ""
    model_version: str = ""
    transformations: tuple[str, ...] = ()
    author: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    chain: tuple[ProvenanceLink, ...] = ()

    def __post_init__(self) -> None:
        """Normalise the order-independent fields and refuse an incoherent record.

        Raises:
            ProvenanceError: If derived or imported provenance names nothing, if
                an ``UNKNOWN`` origin carries content, or if the chain descends.
            KnowledgeSpecError: If the metadata is not canonically serialisable.
        """
        object.__setattr__(self, "artifact_ids", sorted_tuple(self.artifact_ids))
        object.__setattr__(self, "derived_from", sorted_tuple(self.derived_from))
        canonical_payload(dict(self.metadata), field="provenance.metadata")
        self._check_origin_is_supported()
        self._check_chain_is_ordered()

    def _check_origin_is_supported(self) -> None:
        """Refuse an origin the rest of the record does not support.

        Raises:
            ProvenanceError: If the claim the origin makes is not backed by
                anything in the record.
        """
        if self.origin is ProvenanceOrigin.DERIVED and not (
            self.derived_from or self.sources or self.artifact_ids
        ):
            message = (
                "derived knowledge must name what it was derived from; knowledge "
                "detached from its source cannot be checked by anybody"
            )
            raise ProvenanceError(message, context={"origin": self.origin.value})
        if self.origin is ProvenanceOrigin.IMPORTED and not (self.references or self.sources):
            message = "imported knowledge must name the source it was imported from"
            raise ProvenanceError(message, context={"origin": self.origin.value})
        if self.origin is ProvenanceOrigin.MANUAL and not self.author:
            message = "manually entered knowledge must name the person who entered it"
            raise ProvenanceError(message, context={"origin": self.origin.value})
        if self.origin is ProvenanceOrigin.UNKNOWN and self._carries_content():
            message = (
                "provenance of unknown origin must be empty; a half-populated "
                "UNKNOWN is a guess wearing the label for absence"
            )
            raise ProvenanceError(
                message,
                context={"origin": self.origin.value, "populated": self._populated_fields()},
            )

    def _carries_content(self) -> bool:
        """Return whether anything at all is recorded beyond the origin.

        Returns:
            Whether any provenance-bearing field is populated.
        """
        return bool(self._populated_fields())

    def _populated_fields(self) -> list[str]:
        """Return the names of the provenance-bearing fields that are set.

        Returns:
            The field names, sorted, for the refusal message. ``author`` and
            ``metadata`` are excluded: recording who *said* the origin is unknown,
            and why, is exactly the right thing to do.
        """
        populated = {
            "sources": bool(self.sources),
            "references": bool(self.references),
            "artifact_ids": bool(self.artifact_ids),
            "derived_from": bool(self.derived_from),
            "dataset_id": bool(self.dataset_id),
            "experiment_id": bool(self.experiment_id),
            "run_id": bool(self.run_id),
            "model_id": bool(self.model_id),
            "transformations": bool(self.transformations),
            "chain": bool(self.chain),
        }
        return sorted(name for name, present in populated.items() if present)

    def _check_chain_is_ordered(self) -> None:
        """Refuse a chain whose stages run backwards.

        Raises:
            ProvenanceError: If any link sits at a lower rung than the one before
                it.
        """
        previous = -1
        for position, link in enumerate(self.chain):
            rung = link.stage.rung
            if rung < previous:
                message = (
                    "a provenance chain runs from source to knowledge item and "
                    "never backwards; this one descends"
                )
                raise ProvenanceError(
                    message,
                    context={
                        "position": position,
                        "stage": link.stage.value,
                        "reference_id": link.reference_id,
                    },
                )
            previous = rung

    @classmethod
    def unknown(cls, *, author: str = "", detail: str = "") -> KnowledgeProvenance:
        """Return the explicit record that provenance is not known.

        §4 requires that unavailable provenance be marked ``UNKNOWN`` rather than
        left blank or filled in plausibly. This is the constructor for that, and it
        is the default everywhere in this package that provenance is optional.

        Args:
            author: Who is recording that the origin is unknown, where anybody is.
            detail: Why it is unknown - "imported from the 2019 spreadsheet, no
                run identifiers survive" is a far more useful record than silence.

        Returns:
            An empty provenance with ``UNKNOWN`` origin.

        Example:
            >>> lost = KnowledgeProvenance.unknown(detail="pre-platform spreadsheet")
            >>> lost.is_traceable
            False
            >>> lost.metadata["detail"]
            'pre-platform spreadsheet'
        """
        return cls(
            origin=ProvenanceOrigin.UNKNOWN,
            author=author,
            metadata={"detail": detail} if detail else {},
        )

    @property
    def is_traceable(self) -> bool:
        """Return whether this provenance points at anything that can be followed.

        Returns:
            Whether any identifier, source, reference or chain link is recorded.
            Deliberately not a quality judgement and deliberately not a score: it
            answers one mechanical question - is there a thread to pull - and a
            reader deciding whether a claim is well supported has the whole record
            to look at.

        Example:
            >>> KnowledgeProvenance.unknown().is_traceable
            False
        """
        return self._carries_content()

    @property
    def source_ids(self) -> tuple[str, ...]:
        """Return the identifiers of every source, in sorted order.

        Returns:
            The ``ks-`` identifiers.
        """
        return sorted_tuple(source.source_id for source in self.sources)

    @property
    def reference_ids(self) -> tuple[str, ...]:
        """Return the identifiers of every citation, in sorted order.

        Returns:
            The ``kf-`` identifiers.
        """
        return sorted_tuple(reference.reference_id for reference in self.references)

    def with_transformation(self, step: str) -> KnowledgeProvenance:
        """Return a copy with one more transformation recorded at the end.

        Args:
            step: What was done, stated by the caller.

        Returns:
            A new provenance. The original is untouched, and the returned one has
            a different identity - which is the point: §6 requires that a changed
            source produce a different version, and a transformation is a change to
            how the knowledge was reached.

        Raises:
            KnowledgeSpecError: If the step is blank.

        Example:
            >>> base = KnowledgeProvenance(origin=ProvenanceOrigin.ORIGINAL, artifact_ids=("af-1",))
            >>> moved = base.with_transformation("aggregated over folds")
            >>> moved.transformations
            ('aggregated over folds',)
            >>> base.transformations
            ()
        """
        text = require_text(step, field="transformation", subject="a provenance record")
        return KnowledgeProvenance(
            origin=self.origin,
            sources=self.sources,
            references=self.references,
            artifact_ids=self.artifact_ids,
            derived_from=self.derived_from,
            dataset_id=self.dataset_id,
            dataset_version=self.dataset_version,
            experiment_id=self.experiment_id,
            experiment_version=self.experiment_version,
            run_id=self.run_id,
            model_id=self.model_id,
            model_version=self.model_version,
            transformations=(*self.transformations, text),
            author=self.author,
            metadata=self.metadata,
            chain=self.chain,
        )

    def _identity_payload(self) -> dict[str, Any]:
        """Return the mapping the provenance identifier is derived from.

        Returns:
            Every provenance-bearing field. The metadata is excluded: it annotates
            the record rather than constituting it, and a note added to a
            provenance must not change which provenance it is.
        """
        return {
            "origin": self.origin.value,
            "sources": [source.source_id for source in sorted(self.sources, key=str)],
            "references": [
                reference.reference_id for reference in sorted(self.references, key=str)
            ],
            "artifacts": list(self.artifact_ids),
            "derived_from": list(self.derived_from),
            "dataset": self.dataset_id,
            "dataset_version": self.dataset_version,
            "experiment": self.experiment_id,
            "experiment_version": self.experiment_version,
            "run": self.run_id,
            "model": self.model_id,
            "model_version": self.model_version,
            "transformations": list(self.transformations),
            "author": self.author,
            "chain": [link.to_dict() for link in self.chain],
        }

    def fingerprint(self) -> str:
        """Return this provenance's deterministic identifier.

        Returns:
            The identifier under the ``kp-`` prefix. It is folded into every
            version identity, which is how §6's rule - a changed source produces a
            different version - is enforced rather than merely stated.

        Example:
            >>> left = KnowledgeProvenance(origin=ProvenanceOrigin.ORIGINAL, artifact_ids=("af-1",))
            >>> right = KnowledgeProvenance(
            ...     origin=ProvenanceOrigin.ORIGINAL, artifact_ids=("af-1",)
            ... )
            >>> left.fingerprint() == right.fingerprint()
            True
            >>> other = KnowledgeProvenance(
            ...     origin=ProvenanceOrigin.ORIGINAL, artifact_ids=("af-2",)
            ... )
            >>> other.fingerprint() == left.fingerprint()
            False
        """
        return provenance_identity(self._identity_payload())

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "origin": self.origin.value,
                "sources": [source.to_dict() for source in self.sources],
                "references": [reference.to_dict() for reference in self.references],
                "artifact_ids": list(self.artifact_ids),
                "derived_from": list(self.derived_from),
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "experiment_id": self.experiment_id,
                "experiment_version": self.experiment_version,
                "run_id": self.run_id,
                "model_id": self.model_id,
                "model_version": self.model_version,
                "transformations": list(self.transformations),
                "author": self.author,
                "metadata": sorted_mapping(self.metadata),
                "chain": [link.to_dict() for link in self.chain],
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> KnowledgeProvenance:
        """Rebuild provenance from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`. An empty mapping
                yields :meth:`unknown`, so that a document written before a field
                existed reads as "not known" rather than failing.

        Returns:
            The reconstructed provenance.

        Raises:
            KnowledgeSpecError: If the schema version is unsupported or the origin
                is not a member of the vocabulary.
            ProvenanceError: If the stored record is incoherent.
        """
        if not payload:
            return cls.unknown()
        read_schema_version(payload, record="provenance")
        raw = field_str(payload, "origin", default=ProvenanceOrigin.UNKNOWN.value)
        try:
            origin = ProvenanceOrigin(raw)
        except ValueError as exc:
            message = "stored provenance origin is not a member of the vocabulary"
            raise KnowledgeSpecError(
                message,
                context={"value": raw, "known": [item.value for item in ProvenanceOrigin]},
                cause=exc,
            ) from exc
        return cls(
            origin=origin,
            sources=tuple(
                KnowledgeSource.from_dict(entry) for entry in _sequence(payload, "sources")
            ),
            references=tuple(
                KnowledgeReference.from_dict(entry) for entry in _sequence(payload, "references")
            ),
            artifact_ids=field_tuple(payload, "artifact_ids"),
            derived_from=field_tuple(payload, "derived_from"),
            dataset_id=field_str(payload, "dataset_id"),
            dataset_version=field_str(payload, "dataset_version"),
            experiment_id=field_str(payload, "experiment_id"),
            experiment_version=field_str(payload, "experiment_version"),
            run_id=field_str(payload, "run_id"),
            model_id=field_str(payload, "model_id"),
            model_version=field_str(payload, "model_version"),
            transformations=field_tuple(payload, "transformations"),
            author=field_str(payload, "author"),
            metadata=field_mapping(payload, "metadata"),
            chain=tuple(ProvenanceLink.from_dict(entry) for entry in _sequence(payload, "chain")),
        )

    def describe(self) -> dict[str, Any]:
        """Return the provenance as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "provenance_id": self.fingerprint(),
            "is_traceable": self.is_traceable,
            "source_ids": list(self.source_ids),
            "reference_ids": list(self.reference_ids),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if not self.is_traceable:
            return f"{self.origin.value} (nothing recorded)"
        return f"{self.origin.value} ({len(self._populated_fields())} fields recorded)"


def _sequence(payload: Mapping[str, Any], key: str) -> Sequence[Mapping[str, Any]]:
    """Return a list-of-mappings field from a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The entries, or an empty sequence when absent.

    Raises:
        KnowledgeSpecError: If the field is not a list of mappings.
    """
    raw = payload.get(key) or ()
    if not isinstance(raw, list | tuple):
        message = "stored field is not a sequence"
        raise KnowledgeSpecError(message, context={"field": key, "type": type(raw).__name__})
    entries: list[Mapping[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            message = "stored sequence entry is not a mapping"
            raise KnowledgeSpecError(message, context={"field": key, "type": type(entry).__name__})
        entries.append(entry)
    return entries
