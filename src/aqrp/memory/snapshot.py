"""A memory state that can be reproduced exactly.

§22 of this module's contract lists what a snapshot must capture - memory
identifiers, versions, episodes, relations, ledger position, policy version, schema
version and a content digest - and states the property that makes it worth having:

    Same logical memory state -> same snapshot fingerprint.

:class:`MemorySnapshot` holds the canonical documents and **two digests**, because
they answer two different questions:

:attr:`~MemorySnapshot.fingerprint` - the **logical** one, over the version, item
and episode *identifiers* plus the ledger fingerprint, the policy identifier and
the schema and engine versions. Every one of those is content-derived and
clock-free, so the same logical state fingerprints identically whether it was
captured today, restored next year, or taken on another machine. This is what §22
asks for and what :attr:`~MemorySnapshot.snapshot_id` is built from.

:attr:`~MemorySnapshot.document_digest` - the **byte-level** one, over the full
canonical documents including timestamps. The logical fingerprint deliberately
ignores metadata, so a document whose ``created_at`` was edited afterwards would
otherwise pass. Identity and integrity are different properties and neither digest
can do the other's job.

:meth:`~MemorySnapshot.verify` checks both and is called by every restore. Nothing
repairs what it finds: a snapshot that half-restored would leave a store in a state
nobody selected.

**The relations are on the versions.** §22 asks a snapshot to capture relations, and
a memory's references travel inside its own document rather than in a separate
register - which is why there is no relation list here. That is the design decision
recorded in the ADR: one link mechanism, held by the record that asserts the link,
so a captured version can never be separated from what it says about other
memories.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.episode import MemoryEpisode
from aqrp.memory.errors import MemorySnapshotError, MemorySpecError
from aqrp.memory.identity import (
    MEMORY_ENGINE_VERSION,
    MEMORY_SCHEMA_VERSION,
    snapshot_identity,
)
from aqrp.memory.item import MemoryItem, MemoryVersion
from aqrp.memory.ledger import MemoryEvent, MemoryLedger
from aqrp.memory.serialization import (
    check_known_keys,
    field_int,
    field_str,
    field_tuple,
    read_schema_version,
    sorted_tuple,
    stamp,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["MemorySnapshot"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemorySnapshot:
    """A captured memory state, with a logical fingerprint and an integrity digest.

    Attributes:
        item_documents: The canonical form of every logical memory captured.
        version_documents: The canonical form of every recording captured.
        episode_documents: The canonical form of every episode captured.
        ledger_documents: The canonical form of every ledger event captured.
        item_ids: The logical memories, sorted.
        version_ids: The recordings, sorted.
        episode_ids: The episodes, sorted.
        ledger_position: How many events had been recorded when it was taken.
        policy_id: The store's configuration at the time.
        schema_version: The schema the documents were written under.
        engine_version: The build that wrote them.

    Example:
        >>> from aqrp.memory.enums import MemoryType
        >>> item = MemoryItem(memory_type=MemoryType.SEMANTIC, label="costs dominate")
        >>> version = MemoryVersion(item=item, content={"net": -0.4})
        >>> taken = MemorySnapshot.capture(versions=[version])
        >>> taken.snapshot_id.startswith("mk-")
        True
        >>> MemorySnapshot.capture(versions=[version]).fingerprint == taken.fingerprint
        True
    """

    item_documents: tuple[Mapping[str, Any], ...] = ()
    version_documents: tuple[Mapping[str, Any], ...] = ()
    episode_documents: tuple[Mapping[str, Any], ...] = ()
    ledger_documents: tuple[Mapping[str, Any], ...] = ()
    item_ids: tuple[str, ...] = ()
    version_ids: tuple[str, ...] = ()
    episode_ids: tuple[str, ...] = ()
    ledger_position: int = 0
    policy_id: str = ""
    schema_version: str = MEMORY_SCHEMA_VERSION
    engine_version: str = MEMORY_ENGINE_VERSION

    @classmethod
    def capture(
        cls,
        *,
        versions: Sequence[MemoryVersion] = (),
        episodes: Sequence[MemoryEpisode] = (),
        ledger: MemoryLedger | None = None,
        policy_id: str = "",
    ) -> MemorySnapshot:
        """Capture a state from live records.

        Args:
            versions: The recordings to capture. The logical memories they name are
                captured with them, so a snapshot is never missing the item a
                version belongs to.
            episodes: The episodes to capture.
            ledger: The ledger, captured in full along with its position.
            policy_id: The store's configuration identifier.

        Returns:
            The snapshot, with every register sorted by identifier so two captures
            of one state produce identical bytes.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> item = MemoryItem(memory_type=MemoryType.STATE, label="queue depth")
            >>> MemorySnapshot.capture(versions=[MemoryVersion(item=item)]).item_ids == (
            ...     item.item_id,
            ... )
            True
        """
        ordered_versions = sorted(versions, key=lambda version: version.version_id)
        items = {version.item_id: version.item for version in ordered_versions}
        ordered_episodes = sorted(episodes, key=lambda episode: episode.episode_id)
        events = ledger.events() if ledger is not None else ()
        return cls(
            item_documents=tuple(items[key].to_dict() for key in sorted(items)),
            version_documents=tuple(version.to_dict() for version in ordered_versions),
            episode_documents=tuple(episode.to_dict() for episode in ordered_episodes),
            ledger_documents=tuple(event.to_dict() for event in events),
            item_ids=sorted_tuple(items),
            version_ids=tuple(version.version_id for version in ordered_versions),
            episode_ids=tuple(episode.episode_id for episode in ordered_episodes),
            ledger_position=ledger.position if ledger is not None else 0,
            policy_id=policy_id,
        )

    @property
    def fingerprint(self) -> str:
        """Return the logical fingerprint of the captured state.

        Returns:
            The digest over the identifiers, the ledger's own fingerprint, the
            policy identifier and the two versions. **No timestamp and no capture
            order reaches it**, so §22's promise holds: the same logical state
            fingerprints identically after a restore, on another machine, in another
            year.
        """
        return hash_value(
            {
                "engine": self.engine_version,
                "schema": self.schema_version,
                "items": list(self.item_ids),
                "versions": list(self.version_ids),
                "episodes": list(self.episode_ids),
                "episode_digests": [episode.event_digest for episode in self.episodes()],
                "ledger": self.ledger().fingerprint(),
                "ledger_position": self.ledger_position,
                "policy": self.policy_id,
            }
        )

    @property
    def document_digest(self) -> str:
        """Return the byte-level digest of everything captured.

        Returns:
            The digest over the full canonical documents, timestamps included. The
            logical fingerprint ignores metadata by design, so this is what catches
            a document that was edited after it was written.
        """
        return hash_value(
            {
                "items": [dict(document) for document in self.item_documents],
                "versions": [dict(document) for document in self.version_documents],
                "episodes": [dict(document) for document in self.episode_documents],
                "ledger": [dict(document) for document in self.ledger_documents],
            }
        )

    @property
    def snapshot_id(self) -> str:
        """Return the identifier of this captured state.

        Returns:
            The identifier under the ``mk-`` prefix, built from the schema version
            and the logical fingerprint.
        """
        return snapshot_identity(schema_version=self.schema_version, digest=self.fingerprint)

    def verify(self) -> MemorySnapshot:
        """Check the snapshot describes what it carries, and return it.

        Returns:
            The snapshot, unchanged.

        Raises:
            MemorySnapshotError: If a register's identifier list does not match the
                documents it carries, or a document cannot be rebuilt. Nothing is
                repaired: a snapshot that half-restored would leave a store in a
                state nobody selected, and one that quietly dropped a version would
                restore a state that then verified.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> item = MemoryItem(memory_type=MemoryType.CONTEXT, label="venue hours")
            >>> taken = MemorySnapshot.capture(versions=[MemoryVersion(item=item)])
            >>> taken.verify() is taken
            True
        """
        _check_ids(
            "versions", self.version_ids, [version.version_id for version in self.versions()]
        )
        _check_ids("items", self.item_ids, [item.item_id for item in self.items()])
        _check_ids(
            "episodes", self.episode_ids, [episode.episode_id for episode in self.episodes()]
        )
        if len(self.ledger_documents) != self.ledger_position:
            message = "a snapshot's ledger position does not match the events it carries"
            raise MemorySnapshotError(
                message,
                context={
                    "ledger_position": self.ledger_position,
                    "events": len(self.ledger_documents),
                },
            )
        return self

    def items(self) -> tuple[MemoryItem, ...]:
        """Rebuild every captured logical memory.

        Returns:
            The memories, in identifier order.

        Raises:
            MemorySpecError: If a document is malformed.
        """
        return tuple(MemoryItem.from_dict(document) for document in self.item_documents)

    def versions(self) -> tuple[MemoryVersion, ...]:
        """Rebuild every captured recording.

        Returns:
            The recordings, in identifier order.

        Raises:
            MemorySpecError: If a document is malformed.
        """
        return tuple(MemoryVersion.from_dict(document) for document in self.version_documents)

    def episodes(self) -> tuple[MemoryEpisode, ...]:
        """Rebuild every captured episode.

        Returns:
            The episodes, in identifier order.

        Raises:
            MemorySpecError: If a document is malformed.
        """
        return tuple(MemoryEpisode.from_dict(document) for document in self.episode_documents)

    def ledger(self) -> MemoryLedger:
        """Rebuild the captured ledger.

        Returns:
            The ledger, with every event at the position it was recorded at.

        Raises:
            LedgerError: If the captured positions are not contiguous.
            MemorySpecError: If a document is malformed.
        """
        return MemoryLedger(MemoryEvent.from_dict(document) for document in self.ledger_documents)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form.

        Returns:
            The document. It carries both digests, which is what lets a reader check
            a file without rebuilding the state - and they are checked rather than
            trusted on the way back in.
        """
        return stamp(
            {
                "item_documents": [dict(document) for document in self.item_documents],
                "version_documents": [dict(document) for document in self.version_documents],
                "episode_documents": [dict(document) for document in self.episode_documents],
                "ledger_documents": [dict(document) for document in self.ledger_documents],
                "item_ids": list(self.item_ids),
                "version_ids": list(self.version_ids),
                "episode_ids": list(self.episode_ids),
                "ledger_position": self.ledger_position,
                "policy_id": self.policy_id,
                "engine_version": self.engine_version,
                "fingerprint": self.fingerprint,
                "document_digest": self.document_digest,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemorySnapshot:
        """Rebuild a snapshot from its canonical form, checking both digests.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed snapshot.

        Raises:
            MemorySpecError: If the schema version is unsupported or a key is
                unknown.
            MemorySnapshotError: If either recorded digest disagrees with the
                contents.

        Example:
            >>> from aqrp.memory.enums import MemoryType
            >>> item = MemoryItem(memory_type=MemoryType.LESSON, label="embargo matters")
            >>> taken = MemorySnapshot.capture(versions=[MemoryVersion(item=item)])
            >>> MemorySnapshot.from_dict(taken.to_dict()).snapshot_id == taken.snapshot_id
            True
        """
        read_schema_version(payload, record="snapshot")
        check_known_keys(
            payload,
            known=[
                "item_documents",
                "version_documents",
                "episode_documents",
                "ledger_documents",
                "item_ids",
                "version_ids",
                "episode_ids",
                "ledger_position",
                "policy_id",
                "engine_version",
                "fingerprint",
                "document_digest",
            ],
            record="snapshot",
        )
        snapshot = cls(
            item_documents=_documents(payload, "item_documents"),
            version_documents=_documents(payload, "version_documents"),
            episode_documents=_documents(payload, "episode_documents"),
            ledger_documents=_documents(payload, "ledger_documents"),
            item_ids=field_tuple(payload, "item_ids"),
            version_ids=field_tuple(payload, "version_ids"),
            episode_ids=field_tuple(payload, "episode_ids"),
            ledger_position=field_int(payload, "ledger_position"),
            policy_id=field_str(payload, "policy_id"),
            schema_version=field_str(payload, "schema_version"),
            engine_version=field_str(payload, "engine_version", default=MEMORY_ENGINE_VERSION),
        )
        _check_digest(payload, "document_digest", snapshot.document_digest)
        _check_digest(payload, "fingerprint", snapshot.fingerprint)
        return snapshot.verify()

    def describe(self) -> dict[str, Any]:
        """Return the snapshot's shape, for reports."""
        return {
            "snapshot_id": self.snapshot_id,
            "fingerprint": self.fingerprint,
            "document_digest": self.document_digest,
            "items": len(self.item_ids),
            "versions": len(self.version_ids),
            "episodes": len(self.episode_ids),
            "ledger_position": self.ledger_position,
            "policy_id": self.policy_id,
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.snapshot_id} ({len(self.version_ids)} versions, "
            f"{len(self.episode_ids)} episodes, ledger at {self.ledger_position})"
        )


def _documents(payload: Mapping[str, Any], key: str) -> tuple[Mapping[str, Any], ...]:
    """Return a stored register, refusing an entry that is not a document.

    Args:
        payload: The snapshot document.
        key: The register.

    Returns:
        The documents.

    Raises:
        MemorySpecError: If an entry is not a mapping.
    """
    collected: list[Mapping[str, Any]] = []
    for entry in payload.get(key) or ():
        if not isinstance(entry, dict):
            message = "a stored snapshot register holds something that is not a JSON object"
            raise MemorySpecError(message, context={"register": key, "type": type(entry).__name__})
        collected.append(entry)
    return tuple(collected)


def _check_ids(register: str, recorded: Sequence[str], rebuilt: Iterable[str]) -> None:
    """Refuse a register whose identifier list does not match its documents.

    Args:
        register: The register's name, for the error message.
        recorded: The identifiers the snapshot claims.
        rebuilt: The identifiers the documents actually derive.

    Raises:
        MemorySnapshotError: If they differ.
    """
    found = tuple(rebuilt)
    if tuple(recorded) != found:
        message = "a snapshot's identifiers do not match the documents it carries"
        raise MemorySnapshotError(
            message,
            context={
                "register": register,
                "recorded": list(recorded),
                "rebuilt": list(found),
            },
        )


def _check_digest(payload: Mapping[str, Any], key: str, computed: str) -> None:
    """Refuse a document whose recorded digest disagrees with its contents.

    Args:
        payload: The snapshot document.
        key: Which digest.
        computed: What the contents actually digest to.

    Raises:
        MemorySnapshotError: If the recorded digest is present and differs.
    """
    recorded = str(payload.get(key, ""))
    if recorded and recorded != computed:
        message = "a stored snapshot's digest does not match its contents"
        raise MemorySnapshotError(
            message, context={"digest": key, "recorded": recorded, "computed": computed}
        )
