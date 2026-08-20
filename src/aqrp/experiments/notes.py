"""What a person wrote down, kept as evidence rather than as decoration.

A research archive that holds only numbers is missing the half that explains them.
The hypothesis somebody stated before the run, the limitation they noticed while
reading it, the reason a line of enquiry was closed: none of that is derivable from
a P&L curve, all of it is what a reader three years later actually needs, and it is
the first thing lost when notes live in a chat message.

**A note is always attached to something.** An experiment, a run, or an artefact.
A floating observation is not evidence, because nobody can tell what was observed.
Enforced at construction, not by convention.

**Notes are versioned, never edited.** :meth:`ResearchNote.revise` returns a new
note naming the one it supersedes; the original stays exactly as written. A
correction is part of the record - somebody changed their mind, and that is worth
knowing.

**Nothing here generates a note.** No conclusion is derived from a metric, no
interpretation is written from a return series, and there is no method that could.
A ``REJECTION_REASON`` is written by a person who rejected something. An archive
whose interpretations were produced by the same process that produced the numbers
records one opinion twice and calls it corroboration.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import NoteType
from aqrp.experiments.errors import ExperimentSpecError
from aqrp.experiments.identity import canonical_payload, note_identity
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
    from collections.abc import Mapping, Sequence

__all__ = ["ResearchNote"]

#: How much of a note's body a compact rendering shows before eliding it.
_SUMMARY_WIDTH: Final[int] = 60


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchNote:
    """One written note, attached to one subject.

    Attributes:
        note_id: The derived ``nt-`` identifier.
        note_type: What the note is doing, from the closed vocabulary.
        subject_id: The experiment, run or artefact it is about.
        body: The text.
        author: Who wrote it. Recorded because an interpretation is somebody's
            claim, and an unattributed claim cannot be weighed.
        sequence: The ordinal within the subject, so two identical sentences by one
            author about one subject remain two notes.
        supersedes: The note this replaces, if any.
        provenance: Where the record came from.
        tags: Labels. Outside the identity.
        metadata: Structured metadata. Outside the identity.

    Example:
        >>> note = ResearchNote.create(
        ...     note_type=NoteType.LIMITATION,
        ...     subject_id="rn-1",
        ...     body="one instrument, one regime",
        ...     author="rahul",
        ... )
        >>> note.note_id.startswith("nt-")
        True
    """

    note_id: str
    note_type: NoteType
    subject_id: str
    body: str
    author: str = ""
    sequence: int = 1
    supersedes: str = ""
    provenance: Provenance = field(default_factory=Provenance)
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def create(  # noqa: PLR0913 - each argument is one independent field of the note
        cls,
        *,
        note_type: NoteType,
        subject_id: str,
        body: str,
        author: str = "",
        sequence: int = 1,
        supersedes: str = "",
        provenance: Provenance | None = None,
        tags: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> ResearchNote:
        """Write a note and derive its identifier.

        Args:
            note_type: What the note is doing.
            subject_id: What it is about. Required.
            body: The text. Required.
            author: Who wrote it.
            sequence: The ordinal within the subject.
            supersedes: The note this replaces.
            provenance: Where the record came from.
            tags: Labels.
            metadata: Structured metadata.

        Returns:
            The note, with its identity computed.

        Raises:
            ExperimentSpecError: If the subject or body is empty, the sequence is
                not positive, or the metadata is not canonically serialisable.
        """
        if not subject_id:
            message = "a note must be attached to an experiment, run or artefact"
            raise ExperimentSpecError(message, context={"field": "subject_id"})
        if not body.strip():
            message = "a note must say something"
            raise ExperimentSpecError(message, context={"field": "body"})
        if sequence < 1:
            message = "a note sequence ordinal starts at 1"
            raise ExperimentSpecError(message, context={"field": "sequence", "value": sequence})
        return cls(
            note_id=note_identity(
                note_type=note_type.value,
                subject_id=subject_id,
                body=body,
                author=author,
                sequence=sequence,
            ),
            note_type=note_type,
            subject_id=subject_id,
            body=body,
            author=author,
            sequence=sequence,
            supersedes=supersedes,
            provenance=provenance or Provenance(),
            tags=sorted_tuple(tags),
            metadata=sorted_mapping(canonical_payload(dict(metadata or {}), field="note.metadata")),
        )

    def revise(self, body: str, *, author: str = "") -> ResearchNote:
        """Return a new note superseding this one.

        Args:
            body: The corrected text.
            author: Who revised it; defaults to the original author.

        Returns:
            The superseding note, with the next sequence ordinal and this note's
            identifier in ``supersedes``. This note is untouched, because a
            correction is only informative if the reader can see what was
            corrected.
        """
        return ResearchNote.create(
            note_type=self.note_type,
            subject_id=self.subject_id,
            body=body,
            author=author or self.author,
            sequence=self.sequence + 1,
            supersedes=self.note_id,
            provenance=self.provenance,
            tags=self.tags,
            metadata=self.metadata,
        )

    def tagged(self, *tags: str) -> ResearchNote:
        """Return a copy carrying additional labels.

        Args:
            *tags: Labels to add.

        Returns:
            The tagged note, with the same identifier.
        """
        return replace(self, tags=sorted_tuple((*self.tags, *tags)))

    def fingerprint(self) -> str:
        """Return the digest of this note."""
        return hash_value(
            {
                "id": self.note_id,
                "type": self.note_type.value,
                "subject": self.subject_id,
                "body": self.body,
                "author": self.author,
                "sequence": self.sequence,
                "supersedes": self.supersedes,
            }
        )

    def verify_identity(self) -> bool:
        """Return whether the stored identifier is the one this content derives."""
        return self.note_id == note_identity(
            note_type=self.note_type.value,
            subject_id=self.subject_id,
            body=self.body,
            author=self.author,
            sequence=self.sequence,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "note_id": self.note_id,
                "note_type": self.note_type.value,
                "subject_id": self.subject_id,
                "body": self.body,
                "author": self.author,
                "sequence": self.sequence,
                "supersedes": self.supersedes,
                "provenance": self.provenance.to_dict(),
                "tags": list(self.tags),
                "metadata": sorted_mapping(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchNote:
        """Rebuild a note from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed note.

        Raises:
            ExperimentSpecError: If the schema version or the note type is unknown.
        """
        read_schema_version(payload, record="note")
        raw = field_str(payload, "note_type")
        try:
            note_type = NoteType(raw)
        except ValueError as exc:
            message = "stored note type is not a member of the vocabulary"
            raise ExperimentSpecError(
                message,
                context={"value": raw, "known": [item.value for item in NoteType]},
                cause=exc,
            ) from exc
        return cls(
            note_id=field_str(payload, "note_id"),
            note_type=note_type,
            subject_id=field_str(payload, "subject_id"),
            body=field_str(payload, "body"),
            author=field_str(payload, "author"),
            sequence=int(payload.get("sequence", 1)),
            supersedes=field_str(payload, "supersedes"),
            provenance=Provenance.from_dict(field_mapping(payload, "provenance")),
            tags=field_tuple(payload, "tags"),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the note as a JSON-ready mapping."""
        return {
            **self.to_dict(),
            "provenance": self.provenance.describe(),
            "identity_verified": self.verify_identity(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the note as a canonical JSON document."""
        return dump_json(self.to_dict(), indent=indent)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        head = self.body if len(self.body) <= _SUMMARY_WIDTH else f"{self.body[:57]}..."
        return f"[{self.note_type.value}] {self.subject_id}: {head}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ResearchNote(note_id={self.note_id!r}, note_type={self.note_type.value!r}, "
            f"subject_id={self.subject_id!r})"
        )
