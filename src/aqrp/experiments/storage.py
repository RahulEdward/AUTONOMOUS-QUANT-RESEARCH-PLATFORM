"""Where records live, behind a seam that does not care.

:class:`RecordStore` is the protocol. Two implementations ship with Module 022 -
one in memory, one over a directory of canonical JSON files - and the protocol is
shaped so that SQLite, a relational database or an object store can be added later
without a caller changing.

**No external database dependency is introduced.** The reference store is a
dictionary and the durable one is a directory of files, both in the standard
library. A recording layer that required a server to be running would be a
recording layer that stopped recording whenever the server was down - and the run
that broke because the archive was unavailable is exactly the run that most needed
recording.

**Every implementation preserves two invariants**, and they are the whole point of
the seam:

*Identity is content-derived and therefore stable.* Storing the same record twice
is a no-op. Storing different content under an identifier already held raises
:class:`~aqrp.experiments.errors.DuplicateRecordError` rather than overwriting.

*Nothing is ever updated in place.* There is no ``update``, no ``upsert`` and no
``delete`` on the protocol. A correction is a new version with its own identifier,
recorded beside the original. A store that could overwrite would make the archive
unable to distinguish "this is what we found" from "this is what we now say we
found".

**Listings are ordered by identifier, never by insertion.** Insertion order
depends on what a process happened to do first, and a listing that depends on that
is a listing two people cannot compare.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Protocol, runtime_checkable

from aqrp.core.errors import PlatformError
from aqrp.experiments.artifacts import ArtifactRecord, ArtifactRegistry
from aqrp.experiments.errors import DuplicateRecordError, RecordNotFoundError, RecordStorageError
from aqrp.experiments.lineage import LineageEdge, LineageGraph
from aqrp.experiments.notes import ResearchNote
from aqrp.experiments.record import ResearchRecord
from aqrp.experiments.run import RunRecord
from aqrp.experiments.spec import ExperimentSpec
from aqrp.utils.serialization import dump_json, load_json

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

__all__ = [
    "FilesystemRecordStore",
    "InMemoryRecordStore",
    "RecordStore",
]


@runtime_checkable
class RecordStore(Protocol):
    """The durable home of an archive.

    Five registers - specifications, runs, artefacts, notes and ledger entries -
    plus the lineage graph. Each has a ``put``, a ``get`` and a ``list``, and none
    has an ``update`` or a ``delete``.
    """

    def put_experiment(self, spec: ExperimentSpec) -> ExperimentSpec:
        """Record a specification.

        Args:
            spec: The specification, keyed by its experiment version.

        Returns:
            The stored specification; the existing one when the content matches.

        Raises:
            DuplicateRecordError: If the version is held by different content.
        """
        ...

    def get_experiment(self, experiment_version: str) -> ExperimentSpec:
        """Return one specification.

        Args:
            experiment_version: The ``xv-`` identifier.

        Returns:
            The stored specification.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        ...

    def list_experiments(self) -> tuple[ExperimentSpec, ...]:
        """Return every specification, in identifier order."""
        ...

    def put_run(self, run: RunRecord) -> RunRecord:
        """Record or advance a run.

        Args:
            run: The run.

        Returns:
            The stored run. Unlike the other registers this one *replaces*: a run
            legitimately advances through its lifecycle under one identifier, and
            the transition history inside it is what makes that append-only rather
            than destructive. A store cannot tell a legitimate advance from a
            rewrite, so the lifecycle table does - it refuses the moves that would
            constitute one.
        """
        ...

    def get_run(self, run_id: str) -> RunRecord:
        """Return one run.

        Args:
            run_id: The ``rn-`` identifier.

        Returns:
            The stored run.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        ...

    def list_runs(self, experiment_id: str | None = None) -> tuple[RunRecord, ...]:
        """Return runs, in identifier order.

        Args:
            experiment_id: Restrict to one question; ``None`` returns everything.

        Returns:
            The matching runs.
        """
        ...

    def put_artifact(self, artifact: ArtifactRecord) -> ArtifactRecord:
        """Record an artefact.

        Args:
            artifact: The artefact.

        Returns:
            The stored artefact.

        Raises:
            DuplicateRecordError: If the identifier is held by different content.
        """
        ...

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        """Return one artefact.

        Args:
            artifact_id: The ``af-`` identifier.

        Returns:
            The stored artefact.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        ...

    def list_artifacts(self) -> tuple[ArtifactRecord, ...]:
        """Return every artefact, in identifier order."""
        ...

    def put_note(self, note: ResearchNote) -> ResearchNote:
        """Record a note.

        Args:
            note: The note.

        Returns:
            The stored note.

        Raises:
            DuplicateRecordError: If the identifier is held by different content.
        """
        ...

    def get_note(self, note_id: str) -> ResearchNote:
        """Return one note.

        Args:
            note_id: The ``nt-`` identifier.

        Returns:
            The stored note.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        ...

    def list_notes(self, subject_id: str | None = None) -> tuple[ResearchNote, ...]:
        """Return notes, in identifier order.

        Args:
            subject_id: Restrict to one subject; ``None`` returns everything.

        Returns:
            The matching notes.
        """
        ...

    def put_record(self, record: ResearchRecord) -> ResearchRecord:
        """Record a ledger entry.

        Args:
            record: The entry.

        Returns:
            The stored entry.

        Raises:
            DuplicateRecordError: If the identifier is held by different content.
        """
        ...

    def get_record(self, record_id: str) -> ResearchRecord:
        """Return one ledger entry.

        Args:
            record_id: The ``rc-`` identifier.

        Returns:
            The stored entry.

        Raises:
            RecordNotFoundError: If it is not held.
        """
        ...

    def list_records(self, experiment_id: str | None = None) -> tuple[ResearchRecord, ...]:
        """Return ledger entries, in identifier order.

        Args:
            experiment_id: Restrict to one question; ``None`` returns everything.

        Returns:
            The matching entries.
        """
        ...

    def put_edge(self, edge: LineageEdge) -> LineageEdge:
        """Record a derivation.

        Args:
            edge: The edge.

        Returns:
            The stored edge.

        Raises:
            LineageError: If it would create a cycle.
        """
        ...

    def lineage(self) -> LineageGraph:
        """Return the whole derivation graph."""
        ...


class InMemoryRecordStore:
    """The reference store: dictionaries, and the two invariants.

    The store every caller gets by default and the one every other implementation
    is checked against. It holds an archive for the life of a process, which is
    exactly right for a script, a notebook session and a test, and exactly wrong
    for anything that must survive a restart -
    :class:`FilesystemRecordStore` is for that.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> store = InMemoryRecordStore()
        >>> spec = ExperimentSpec(objective="q")
        >>> store.put_experiment(spec) is spec
        True
        >>> store.get_experiment(spec.experiment_version) is spec
        True
    """

    __slots__ = ("_artifacts", "_experiments", "_lineage", "_notes", "_records", "_runs")

    def __init__(self) -> None:
        """Build an empty store."""
        self._experiments: dict[str, ExperimentSpec] = {}
        self._runs: dict[str, RunRecord] = {}
        self._artifacts = ArtifactRegistry()
        self._notes: dict[str, ResearchNote] = {}
        self._records: dict[str, ResearchRecord] = {}
        self._lineage = LineageGraph()

    # -- specifications ---------------------------------------------------

    def put_experiment(self, spec: ExperimentSpec) -> ExperimentSpec:
        """Record a specification. See :meth:`RecordStore.put_experiment`."""
        return _admit(self._experiments, spec.experiment_version, spec, kind="experiment")

    def get_experiment(self, experiment_version: str) -> ExperimentSpec:
        """Return one specification. See :meth:`RecordStore.get_experiment`."""
        return _require(self._experiments, experiment_version, kind="experiment")

    def list_experiments(self) -> tuple[ExperimentSpec, ...]:
        """Return every specification, in identifier order."""
        return tuple(self._experiments[key] for key in sorted(self._experiments))

    # -- runs -------------------------------------------------------------

    def put_run(self, run: RunRecord) -> RunRecord:
        """Record or advance a run. See :meth:`RecordStore.put_run`."""
        self._runs[run.run_id] = run
        return run

    def get_run(self, run_id: str) -> RunRecord:
        """Return one run. See :meth:`RecordStore.get_run`."""
        return _require(self._runs, run_id, kind="run")

    def list_runs(self, experiment_id: str | None = None) -> tuple[RunRecord, ...]:
        """Return runs, in identifier order. See :meth:`RecordStore.list_runs`."""
        return tuple(
            self._runs[key]
            for key in sorted(self._runs)
            if experiment_id is None or self._runs[key].experiment_id == experiment_id
        )

    # -- artefacts --------------------------------------------------------

    def put_artifact(self, artifact: ArtifactRecord) -> ArtifactRecord:
        """Record an artefact. See :meth:`RecordStore.put_artifact`."""
        return self._artifacts.register(artifact)

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        """Return one artefact. See :meth:`RecordStore.get_artifact`."""
        return self._artifacts.get(artifact_id)

    def list_artifacts(self) -> tuple[ArtifactRecord, ...]:
        """Return every artefact, in identifier order."""
        return self._artifacts.list()

    @property
    def artifacts(self) -> ArtifactRegistry:
        """Return the artefact register itself, for the richer queries it offers."""
        return self._artifacts

    # -- notes ------------------------------------------------------------

    def put_note(self, note: ResearchNote) -> ResearchNote:
        """Record a note. See :meth:`RecordStore.put_note`."""
        return _admit(self._notes, note.note_id, note, kind="note")

    def get_note(self, note_id: str) -> ResearchNote:
        """Return one note. See :meth:`RecordStore.get_note`."""
        return _require(self._notes, note_id, kind="note")

    def list_notes(self, subject_id: str | None = None) -> tuple[ResearchNote, ...]:
        """Return notes, in identifier order. See :meth:`RecordStore.list_notes`."""
        return tuple(
            self._notes[key]
            for key in sorted(self._notes)
            if subject_id is None or self._notes[key].subject_id == subject_id
        )

    # -- ledger entries ---------------------------------------------------

    def put_record(self, record: ResearchRecord) -> ResearchRecord:
        """Record a ledger entry. See :meth:`RecordStore.put_record`."""
        return _admit(self._records, record.record_id, record, kind="record")

    def get_record(self, record_id: str) -> ResearchRecord:
        """Return one ledger entry. See :meth:`RecordStore.get_record`."""
        return _require(self._records, record_id, kind="record")

    def list_records(self, experiment_id: str | None = None) -> tuple[ResearchRecord, ...]:
        """Return ledger entries, in identifier order."""
        return tuple(
            self._records[key]
            for key in sorted(self._records)
            if experiment_id is None or self._records[key].experiment.experiment_id == experiment_id
        )

    # -- lineage ----------------------------------------------------------

    def put_edge(self, edge: LineageEdge) -> LineageEdge:
        """Record a derivation. See :meth:`RecordStore.put_edge`."""
        return self._lineage.add(edge)

    def lineage(self) -> LineageGraph:
        """Return the whole derivation graph."""
        return self._lineage

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"InMemoryRecordStore(experiments={len(self._experiments)}, "
            f"runs={len(self._runs)}, artifacts={len(self._artifacts)}, "
            f"records={len(self._records)})"
        )


class FilesystemRecordStore:
    """A durable store: one directory per register, one canonical JSON file per record.

    Chosen over SQLite for the reference durable implementation for three reasons.
    The files are readable without this platform installed, which matters for an
    archive meant to outlive it. They diff and they merge, so an archive can live
    in version control beside the code that produced it. And a partial write
    damages one record rather than a database, which is the failure mode a research
    archive should prefer.

    A record is written once. Writing identical content again is a no-op; writing
    different content under an existing identifier raises rather than replacing.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> with tempfile.TemporaryDirectory() as directory:
        ...     store = FilesystemRecordStore(Path(directory))
        ...     spec = store.put_experiment(ExperimentSpec(objective="q"))
        ...     reopened = FilesystemRecordStore(Path(directory))
        ...     reopened.get_experiment(spec.experiment_version) == spec
        True
    """

    __slots__ = ("_root",)

    #: Sub-directory per register.
    _DIRECTORIES: ClassVar[dict[str, str]] = {
        "experiment": "experiments",
        "run": "runs",
        "artifact": "artifacts",
        "note": "notes",
        "record": "records",
    }

    #: File the lineage graph is kept in, as a single canonical document.
    _LINEAGE_FILE = "lineage.json"

    def __init__(self, root: Path) -> None:
        """Open or create an archive under a directory.

        Args:
            root: The archive's root directory. Created if absent, along with a
                sub-directory per register.

        Raises:
            RecordStorageError: If the directories cannot be created.
        """
        self._root = root
        try:
            for name in self._DIRECTORIES.values():
                (root / name).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            message = "the archive directory could not be created"
            raise RecordStorageError(
                message, context={"root": str(root), "reason": str(exc)}, cause=exc
            ) from exc

    # -- file helpers -----------------------------------------------------

    def _path(self, kind: str, identifier: str) -> Path:
        """Return the file one record lives in.

        Args:
            kind: The register.
            identifier: The record's identifier.

        Returns:
            The path.

        Raises:
            RecordStorageError: If the identifier is not a safe file name. Every
                identifier this module derives is hex under a two-letter prefix; one
                that is not was constructed rather than derived, and letting it
                through would let a crafted name write outside the archive.
        """
        from aqrp.core.identifiers import is_valid_identifier  # noqa: PLC0415 - keeps imports flat

        if not identifier or not is_valid_identifier(identifier) or "/" in identifier:
            message = "that record identifier is not usable as a file name"
            raise RecordStorageError(message, context={"kind": kind, "identifier": identifier})
        return self._root / self._DIRECTORIES[kind] / f"{identifier}.json"

    def _write(self, kind: str, identifier: str, payload: dict[str, Any]) -> bool:
        """Write a record, refusing to replace different content.

        Args:
            kind: The register.
            identifier: The record's identifier.
            payload: The canonical form.

        Returns:
            ``True`` when the file was written, ``False`` when identical content
            was already there.

        Raises:
            DuplicateRecordError: If the file holds different content.
            RecordStorageError: If the write fails.
        """
        path = self._path(kind, identifier)
        text = dump_json(payload, indent=2)
        if path.exists():
            existing = self._read_text(path)
            if existing == text:
                return False
            message = "that identifier is already held by different content"
            raise DuplicateRecordError(
                message, context={"kind": kind, "identifier": identifier, "path": str(path)}
            )
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            message = "the record could not be written"
            raise RecordStorageError(
                message,
                context={"kind": kind, "identifier": identifier, "reason": str(exc)},
                cause=exc,
            ) from exc
        return True

    def _read_text(self, path: Path) -> str:
        """Read a file, converting an I/O failure into a storage error.

        Args:
            path: The file.

        Returns:
            Its text.

        Raises:
            RecordStorageError: If it cannot be read.
        """
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            message = "the record could not be read"
            raise RecordStorageError(
                message, context={"path": str(path), "reason": str(exc)}, cause=exc
            ) from exc

    def _load(self, kind: str, identifier: str) -> dict[str, Any]:
        """Load one record's canonical form.

        Args:
            kind: The register.
            identifier: The record's identifier.

        Returns:
            The stored mapping.

        Raises:
            RecordNotFoundError: If the file does not exist.
            RecordStorageError: If it exists and is not a JSON object.
        """
        path = self._path(kind, identifier)
        if not path.exists():
            message = "no record is stored under that identifier"
            raise RecordNotFoundError(message, context={"kind": kind, "identifier": identifier})
        try:
            parsed = load_json(self._read_text(path))
        except PlatformError as exc:
            message = "the stored record could not be decoded"
            raise RecordStorageError(
                message,
                context={"kind": kind, "identifier": identifier, "path": str(path)},
                cause=exc,
            ) from exc
        if not isinstance(parsed, dict):
            message = "the stored record is not a JSON object"
            raise RecordStorageError(message, context={"kind": kind, "identifier": identifier})
        return parsed

    def _load_all(self, kind: str) -> Iterable[dict[str, Any]]:
        """Load every record in a register, in file-name order.

        Args:
            kind: The register.

        Yields:
            The stored mappings.
        """
        directory = self._root / self._DIRECTORIES[kind]
        for path in sorted(directory.glob("*.json")):
            yield self._load(kind, path.stem)

    # -- specifications ---------------------------------------------------

    def put_experiment(self, spec: ExperimentSpec) -> ExperimentSpec:
        """Record a specification. See :meth:`RecordStore.put_experiment`."""
        self._write("experiment", spec.experiment_version, spec.to_dict())
        return spec

    def get_experiment(self, experiment_version: str) -> ExperimentSpec:
        """Return one specification. See :meth:`RecordStore.get_experiment`."""
        return ExperimentSpec.from_dict(self._load("experiment", experiment_version))

    def list_experiments(self) -> tuple[ExperimentSpec, ...]:
        """Return every specification, in identifier order."""
        return tuple(ExperimentSpec.from_dict(item) for item in self._load_all("experiment"))

    # -- runs -------------------------------------------------------------

    def put_run(self, run: RunRecord) -> RunRecord:
        """Record or advance a run.

        Args:
            run: The run.

        Returns:
            The stored run. A run's file is rewritten as it advances - see
            :meth:`RecordStore.put_run` for why that is not an exception to the
            immutability rule.

        Raises:
            RecordStorageError: If the write fails.
        """
        path = self._path("run", run.run_id)
        try:
            path.write_text(dump_json(run.to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:
            message = "the run could not be written"
            raise RecordStorageError(
                message, context={"run_id": run.run_id, "reason": str(exc)}, cause=exc
            ) from exc
        return run

    def get_run(self, run_id: str) -> RunRecord:
        """Return one run. See :meth:`RecordStore.get_run`."""
        return RunRecord.from_dict(self._load("run", run_id))

    def list_runs(self, experiment_id: str | None = None) -> tuple[RunRecord, ...]:
        """Return runs, in identifier order. See :meth:`RecordStore.list_runs`."""
        runs = (RunRecord.from_dict(item) for item in self._load_all("run"))
        return tuple(
            item for item in runs if experiment_id is None or item.experiment_id == experiment_id
        )

    # -- artefacts --------------------------------------------------------

    def put_artifact(self, artifact: ArtifactRecord) -> ArtifactRecord:
        """Record an artefact. See :meth:`RecordStore.put_artifact`."""
        self._write("artifact", artifact.artifact_id, artifact.to_dict())
        return artifact

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        """Return one artefact. See :meth:`RecordStore.get_artifact`."""
        return ArtifactRecord.from_dict(self._load("artifact", artifact_id))

    def list_artifacts(self) -> tuple[ArtifactRecord, ...]:
        """Return every artefact, in identifier order."""
        return tuple(ArtifactRecord.from_dict(item) for item in self._load_all("artifact"))

    # -- notes ------------------------------------------------------------

    def put_note(self, note: ResearchNote) -> ResearchNote:
        """Record a note. See :meth:`RecordStore.put_note`."""
        self._write("note", note.note_id, note.to_dict())
        return note

    def get_note(self, note_id: str) -> ResearchNote:
        """Return one note. See :meth:`RecordStore.get_note`."""
        return ResearchNote.from_dict(self._load("note", note_id))

    def list_notes(self, subject_id: str | None = None) -> tuple[ResearchNote, ...]:
        """Return notes, in identifier order. See :meth:`RecordStore.list_notes`."""
        notes = (ResearchNote.from_dict(item) for item in self._load_all("note"))
        return tuple(item for item in notes if subject_id is None or item.subject_id == subject_id)

    # -- ledger entries ---------------------------------------------------

    def put_record(self, record: ResearchRecord) -> ResearchRecord:
        """Record a ledger entry. See :meth:`RecordStore.put_record`."""
        self._write("record", record.record_id, record.to_dict())
        return record

    def get_record(self, record_id: str) -> ResearchRecord:
        """Return one ledger entry. See :meth:`RecordStore.get_record`."""
        return ResearchRecord.from_dict(self._load("record", record_id))

    def list_records(self, experiment_id: str | None = None) -> tuple[ResearchRecord, ...]:
        """Return ledger entries, in identifier order."""
        records = (ResearchRecord.from_dict(item) for item in self._load_all("record"))
        return tuple(
            item
            for item in records
            if experiment_id is None or item.experiment.experiment_id == experiment_id
        )

    # -- lineage ----------------------------------------------------------

    def put_edge(self, edge: LineageEdge) -> LineageEdge:
        """Record a derivation, rewriting the graph document.

        Args:
            edge: The edge.

        Returns:
            The stored edge.

        Raises:
            LineageError: If it would create a cycle. The document on disk is
                untouched when that happens - the graph is validated in memory
                first, so a refused edge cannot leave a half-written archive.
            RecordStorageError: If the write fails.
        """
        graph = self.lineage()
        stored = graph.add(edge)
        path = self._root / self._LINEAGE_FILE
        try:
            path.write_text(dump_json(graph.to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:
            message = "the lineage graph could not be written"
            raise RecordStorageError(
                message, context={"path": str(path), "reason": str(exc)}, cause=exc
            ) from exc
        return stored

    def lineage(self) -> LineageGraph:
        """Return the whole derivation graph, read from its document."""
        path = self._root / self._LINEAGE_FILE
        if not path.exists():
            return LineageGraph()
        parsed = load_json(self._read_text(path))
        if not isinstance(parsed, dict):
            message = "the stored lineage graph is not a JSON object"
            raise RecordStorageError(message, context={"path": str(path)})
        return LineageGraph.from_dict(parsed)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"FilesystemRecordStore(root={str(self._root)!r})"


def _admit[T](registry: dict[str, T], key: str, value: T, *, kind: str) -> T:
    """Store a value under a key, refusing to replace different content.

    Args:
        registry: The register.
        key: The identifier.
        value: The record.
        kind: The register's name, for the error message.

    Returns:
        The stored record - the existing one when it is equal.

    Raises:
        DuplicateRecordError: If the key is held by a different record.
    """
    existing = registry.get(key)
    if existing is not None:
        if existing != value:
            message = "that identifier is already held by different content"
            raise DuplicateRecordError(message, context={"kind": kind, "identifier": key})
        return existing
    registry[key] = value
    return value


def _require[T](registry: dict[str, T], key: str, *, kind: str) -> T:
    """Return a stored value, or raise.

    Args:
        registry: The register.
        key: The identifier.
        kind: The register's name, for the error message.

    Returns:
        The record.

    Raises:
        RecordNotFoundError: If it is not held.
    """
    value = registry.get(key)
    if value is None:
        message = "no record is stored under that identifier"
        raise RecordNotFoundError(message, context={"kind": kind, "identifier": key})
    return value
