"""Checkpoints, resume and crash recovery.

A load of a hundred million candles takes minutes; a conversion of a directory
of them takes hours. Losing that to a cancelled terminal, a full disk or a
machine reboot is unacceptable, and "start again" is not a recovery strategy at
that scale.

A checkpoint records how far a load got. On restart the loader reads it, skips
what is already done, and continues. Three properties make that safe:

**Written atomically.** A checkpoint half-written during a crash is worse than
none, because it would be trusted. Every write goes through
:func:`~aqrp.utils.paths.atomic_write_text`, so a reader sees either the
previous checkpoint or the new one.

**Bound to the source and the spec.** A checkpoint records the source's size,
modification time and the spec's fingerprint. If the file changed, or is being
read differently, the checkpoint is *refused* rather than applied - resuming
into a changed file produces a dataset that is a splice of two different files
and looks perfectly normal.

**Written at chunk boundaries only.** A checkpoint claiming rows that were
never flushed would cause a resume to skip them. Writing after the flush costs
at most one chunk of repeated work and can never lose data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import SerializationError, ValidationError
from aqrp.utils.paths import atomic_write_text, ensure_directory
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from aqrp.data.spec import LoadSpec

__all__ = ["Checkpoint", "CheckpointStore"]

#: The checkpoint format's own version. A checkpoint written by a newer build
#: is ignored rather than misread - the same rule the database migrations use,
#: for the same reason.
CHECKPOINT_VERSION = 1


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """How far a load got, and against what.

    Attributes:
        spec_fingerprint: Digest of the spec the load was running under.
        source_size: The source's size in bytes when the checkpoint was taken.
        source_mtime: The source's modification time, as an epoch float.
        rows_written: Rows successfully flushed.
        chunks_written: Chunks flushed.
        last_timestamp: The final bar's timestamp, ISO-formatted. Recorded so a
            resume can be *verified* - the row count says where to restart, and
            this says whether restarting there lands where it should.
        rejected: Rows rejected so far, so a resumed load's report covers the
            whole file rather than only the second half.
        updated_at: When the checkpoint was written.
        version: Checkpoint format version.

    Example:
        >>> checkpoint = Checkpoint(spec_fingerprint="abc", rows_written=1000)
        >>> checkpoint.rows_written
        1000
        >>> Checkpoint.from_dict(checkpoint.to_dict()) == checkpoint
        True
    """

    spec_fingerprint: str
    source_size: int = 0
    source_mtime: float = 0.0
    rows_written: int = 0
    chunks_written: int = 0
    last_timestamp: str = ""
    rejected: int = 0
    updated_at: str = ""
    version: int = CHECKPOINT_VERSION
    detail: dict[str, Any] = field(default_factory=dict, compare=False)

    def to_dict(self) -> dict[str, Any]:
        """Return the checkpoint as a JSON-ready mapping."""
        return {
            "version": self.version,
            "spec_fingerprint": self.spec_fingerprint,
            "source_size": self.source_size,
            "source_mtime": self.source_mtime,
            "rows_written": self.rows_written,
            "chunks_written": self.chunks_written,
            "last_timestamp": self.last_timestamp,
            "rejected": self.rejected,
            # Not defaulted to "now": a checkpoint must round-trip to an equal
            # value, and a serialiser that invents a field breaks that.
            # `CheckpointStore.snapshot` is where the stamp is applied.
            "updated_at": self.updated_at,
            "detail": dict(self.detail),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Checkpoint:
        """Rebuild a checkpoint from stored JSON.

        Args:
            payload: The stored mapping.

        Returns:
            The checkpoint.

        Raises:
            ValidationError: If the payload is not a checkpoint, or was written
                by a newer format version. Refused rather than best-effort
                parsed: a checkpoint is trusted to skip rows, and a
                misinterpreted one silently drops data.
        """
        version = int(payload.get("version", 0))
        if version > CHECKPOINT_VERSION:
            message = "checkpoint was written by a newer build"
            raise ValidationError(
                message, context={"found": version, "understood": CHECKPOINT_VERSION}
            )
        fingerprint = payload.get("spec_fingerprint")
        if not isinstance(fingerprint, str) or not fingerprint:
            message = "checkpoint has no spec fingerprint"
            raise ValidationError(message, context={"keys": sorted(payload)})

        return cls(
            spec_fingerprint=fingerprint,
            source_size=int(payload.get("source_size", 0)),
            source_mtime=float(payload.get("source_mtime", 0.0)),
            rows_written=int(payload.get("rows_written", 0)),
            chunks_written=int(payload.get("chunks_written", 0)),
            last_timestamp=str(payload.get("last_timestamp", "")),
            rejected=int(payload.get("rejected", 0)),
            updated_at=str(payload.get("updated_at", "")),
            version=version or CHECKPOINT_VERSION,
            detail=dict(payload.get("detail") or {}),
        )

    def applies_to(self, spec: LoadSpec) -> tuple[bool, str]:
        """Return whether this checkpoint may be used to resume a load.

        Args:
            spec: The spec the resumed load is running under.

        Returns:
            A ``(usable, reason)`` pair. The reason is populated in both cases,
            because "resuming from row 4,000,000" and "ignoring a checkpoint
            because the file changed" are both facts an operator needs in the
            log.

        Three ways a checkpoint stops applying, each of which would otherwise
        produce a dataset that is a splice of two different reads and looks
        entirely normal: the spec changed, the file grew or shrank, or the file
        was rewritten in place.
        """
        if self.spec_fingerprint != spec.fingerprint():
            return False, "the source is being read differently than when the checkpoint was taken"

        try:
            stat = spec.path.stat()
        except OSError:
            return False, "the source no longer exists"

        if self.source_size and stat.st_size != self.source_size:
            return False, (
                f"the source changed size: {self.source_size:,} bytes at checkpoint, "
                f"{stat.st_size:,} now"
            )
        if self.source_mtime and abs(stat.st_mtime - self.source_mtime) > 1.0:
            return False, "the source was modified after the checkpoint was taken"

        return True, f"resuming after {self.rows_written:,} row(s)"

    def describe(self) -> str:
        """Return a one-line summary for the log."""
        return (
            f"{self.rows_written:,} rows in {self.chunks_written:,} chunks"
            f"{f' to {self.last_timestamp}' if self.last_timestamp else ''}"
        )


class CheckpointStore:
    """Reads and writes checkpoints for a directory of loads.

    Args:
        directory: Where checkpoints live. Created on first write.
        interval_rows: Rows between writes. A checkpoint costs an atomic file
            write; taking one per chunk on a fast source would make the
            checkpointing dominate the load, and taking one per gigabyte would
            make a crash expensive. The default trades at most a few seconds of
            repeated work against a negligible write cost.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     store = CheckpointStore(Path(tmp))
        ...     _ = store.write("abc123", Checkpoint(spec_fingerprint="abc123", rows_written=500))
        ...     restored = store.read("abc123")
        ...     restored.rows_written
        500
    """

    __slots__ = ("_directory", "_interval_rows")

    def __init__(self, directory: Path | str, *, interval_rows: int = 1_000_000) -> None:
        """Initialise the store.

        Raises:
            ValidationError: If the interval is not positive.
        """
        if interval_rows < 1:
            message = "checkpoint interval must be positive"
            raise ValidationError(message, context={"interval_rows": interval_rows})
        self._directory = Path(directory)
        self._interval_rows = interval_rows

    @property
    def directory(self) -> Path:
        """Return where checkpoints are stored."""
        return self._directory

    @property
    def interval_rows(self) -> int:
        """Return how many rows pass between checkpoints."""
        return self._interval_rows

    def path_for(self, key: str) -> Path:
        """Return the file a key's checkpoint lives in.

        Args:
            key: The load's key, normally a spec fingerprint.

        Returns:
            The path.

        Raises:
            ValidationError: If the key contains a path separator or is empty.
                Refused rather than sanitised: a key reaching this method is
                always a fingerprint the platform produced, so a strange one is
                a bug, and quietly rewriting it would hide it.
        """
        if not key or "/" in key or "\\" in key or key in {".", ".."}:
            message = "unsafe checkpoint key"
            raise ValidationError(message, context={"key": key})
        return self._directory / f"{key}.checkpoint.json"

    def read(self, key: str) -> Checkpoint | None:
        """Return a stored checkpoint.

        Args:
            key: The load's key.

        Returns:
            The checkpoint, or ``None`` when none is stored or the stored one
            is unreadable. Unreadable returns ``None`` rather than raising: a
            corrupt checkpoint means the load starts from the beginning, which
            is correct and recoverable, while raising would leave the operator
            unable to load the file at all until they deleted a file they do
            not know about.
        """
        path = self.path_for(key)
        if not path.is_file():
            return None
        try:
            return Checkpoint.from_dict(load_json(path.read_text(encoding="utf-8")))
        except (OSError, ValidationError, SerializationError, TypeError, ValueError):
            return None

    def write(self, key: str, checkpoint: Checkpoint) -> Path:
        """Store a checkpoint atomically.

        Args:
            key: The load's key.
            checkpoint: What to store.

        Returns:
            The path written.

        Raises:
            SerializationError: If the checkpoint cannot be written.
        """
        ensure_directory(self._directory)
        return atomic_write_text(self.path_for(key), dump_json(checkpoint.to_dict()) + "\n")

    def clear(self, key: str) -> bool:
        """Delete a checkpoint.

        Args:
            key: The load's key.

        Returns:
            ``True`` when one was deleted.

        Called when a load completes. A stale checkpoint left behind would make
        the *next* load of the same file skip most of it, which is the worst
        failure this module could have - so clearing is part of the success
        path rather than a cleanup task.
        """
        path = self.path_for(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def should_write(self, rows_since_last: int) -> bool:
        """Return whether enough rows have passed to warrant a checkpoint.

        Args:
            rows_since_last: Rows flushed since the last checkpoint.

        Returns:
            ``True`` when the interval has elapsed.
        """
        return rows_since_last >= self._interval_rows

    def snapshot(
        self,
        spec: LoadSpec,
        *,
        rows: int,
        chunks: int,
        last_timestamp: datetime | None = None,
        rejected: int = 0,
    ) -> Checkpoint:
        """Build a checkpoint for the current state of a load.

        Args:
            spec: The spec being loaded under.
            rows: Rows flushed.
            chunks: Chunks flushed.
            last_timestamp: The last bar's timestamp.
            rejected: Rows rejected so far.

        Returns:
            The checkpoint, carrying the source's size and modification time so
            a later resume can tell whether the file changed underneath it.
        """
        try:
            stat = spec.path.stat()
            size, mtime = stat.st_size, stat.st_mtime
        except OSError:
            size, mtime = 0, 0.0

        return Checkpoint(
            spec_fingerprint=spec.fingerprint(),
            source_size=size,
            source_mtime=mtime,
            rows_written=rows,
            chunks_written=chunks,
            last_timestamp=last_timestamp.isoformat() if last_timestamp else "",
            rejected=rejected,
            updated_at=datetime.now(tz=UTC).isoformat(),
            detail={"symbol": spec.symbol, "timeframe": spec.timeframe},
        )

    def prune(self, *, keep: int = 100) -> int:
        """Delete the oldest checkpoints beyond a limit.

        Args:
            keep: How many to retain.

        Returns:
            How many were deleted.

        Checkpoints for loads that were abandoned rather than completed
        accumulate. Bounded so a directory of them cannot grow without limit,
        and oldest-first so a recent abandoned load stays resumable.
        """
        try:
            stored = sorted(
                self._directory.glob("*.checkpoint.json"), key=lambda p: p.stat().st_mtime
            )
        except OSError:
            return 0

        deleted = 0
        for path in stored[: max(0, len(stored) - keep)]:
            path.unlink(missing_ok=True)
            deleted += 1
        return deleted
