"""Module 022 - Experiment tracking and research records.

**Module 022 records research; it does not perform research.**

That sentence is the module. Everything below is what it takes to mean it::

    from aqrp.experiments import (
        ArtifactType,
        DerivationReason,
        ExperimentSpec,
        ExperimentTracker,
        NoteType,
    )

    tracker = ExperimentTracker()

    spec = tracker.create_experiment(
        ExperimentSpec(
            objective="does the 20/50 cross survive realistic costs on EURUSD?",
            hypothesis="no - the edge is inside the spread",
            dataset_id="eurusd-m1",
            dataset_version="2026-08-01",
            strategy_id="ma-cross",
            parameters={"fast": 20, "slow": 50},
            seed=20260820,
        )
    )

    run = tracker.create_run(spec)  # recorded in CREATED, before any work
    run = tracker.start_run(run.run_id)  # CREATED -> RUNNING

    # Module 013 ran the backtest; Module 019 measured it; Module 021 searched.
    # This module is handed what they produced, as canonical payloads.
    tracker.record_artifact(
        run.run_id,
        artifact_type=ArtifactType.BACKTEST_RESULT,
        content=backtest_result.describe(),
        producer_module="engine",
        role="backtest",
    )
    tracker.record_metrics(run.run_id, {"risk.sharpe": 0.41})

    entry = tracker.complete_run(run.run_id)  # RUNNING -> COMPLETED, entry written

    entry.manifest.assess().level  # EXACT, PARTIAL or UNKNOWN - never assumed
    tracker.ancestors(artifact_id)  # what this came from
    tracker.verify()  # what is no longer what it said it was

Seven properties, each of which cost something to have.

**Every identifier is a digest of content.** No clock, no random token, no process
identifier, no machine address. Identical inputs produce identical identifiers on
any machine in any year, which is what makes "have we already run this?" a lookup
rather than a search - and what makes an accidental re-run distinguishable from a
deliberate repeat, since only the declared attempt ordinal separates them.

**A failed run can never become a completed one.** The lifecycle table is total,
its five endings are terminal, and ``COMPLETED`` is reachable only from
``RUNNING``. Everything that did not complete carries a required reason.

**Records are append-only and then frozen.** A correction is a new version naming
the one it supersedes; the original stays exactly as it was. Nothing here
overwrites, and nothing here repairs a corrupted record - verification reports it
and leaves it alone.

**Lineage is stated, acyclic and deterministic.** Every edge was recorded by
somebody, carries a reason from a closed vocabulary, and is refused if it would
close a loop. Traversal returns the same list in every process.

**Reproducibility is assessed, never assumed.** ``EXACT`` requires all eleven
required components including a pinned, clean code revision. A missing seed makes
the level ``PARTIAL`` and says which component is missing.

**Comparison describes and never ranks.** No score, no winner, no best. Two studies
that differ in their costs or their sample produced numbers that are not comparable,
and choosing between them is a research judgement a person makes and signs.

**No tag is derived from a result.** ``best``, ``profitable``, ``promising`` and
their relatives are refused at the boundary. A verdict in this archive is a note
with an author on it.

What this module cannot do, structurally rather than by convention: generate a
strategy, search for one, optimise a parameter, sweep a space, rank candidates,
score anything, fit a model, or start any of the above. It imports none of the
modules whose work it records - every result arrives as a canonical payload - so
there is nothing here to call. See ADR-0031.

Boundary
    Layer: **application**. May import kernel, utility, domain, configuration,
    observability and ports, and nothing else. Declared in ``architecture.yaml``
    under ``boundaries:`` and recorded in
    ``docs/adr/0031-module-022-records-research-and-does-not-perform-it.md``.

See :doc:`/EXPERIMENTS` for the full description and ``docs/ROADMAP.md`` for this
module's dependencies and completion criteria.
"""

from __future__ import annotations

from aqrp.experiments.artifacts import ArtifactRecord, ArtifactRegistry
from aqrp.experiments.bridge import as_port_record, to_experiment_status, to_run_status
from aqrp.experiments.cache import DEFAULT_CACHE_ENTRIES, LookupCache
from aqrp.experiments.comparison import (
    COMPARISON_NOTE,
    ExperimentComparison,
    FieldDifference,
    compare_experiments,
    compare_records,
    compare_runs,
    diff_payload,
)
from aqrp.experiments.enums import (
    ActorKind,
    ArtifactType,
    DerivationReason,
    DifferenceKind,
    IntegrityIssueKind,
    NoteType,
    RecordKind,
    ReproducibilityLevel,
    RunState,
)
from aqrp.experiments.errors import (
    DuplicateRecordError,
    ExperimentsError,
    ExperimentSpecError,
    ImmutableRecordError,
    IntegrityViolationError,
    LifecycleTransitionError,
    LineageError,
    RecordNotFoundError,
    RecordStorageError,
)
from aqrp.experiments.identity import (
    RECORD_SCHEMA_VERSION,
    RECORDING_ENGINE_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    artifact_identity,
    content_digest,
    experiment_identity,
    experiment_version_identity,
    note_identity,
    record_identity,
    run_identity,
)
from aqrp.experiments.integrity import (
    IntegrityIssue,
    IntegrityReport,
    verify_archive,
    verify_artifact,
    verify_lineage,
    verify_record,
    verify_run,
)
from aqrp.experiments.lifecycle import (
    TRANSITIONS,
    LifecycleTransition,
    RunLifecycle,
    permitted_transitions,
)
from aqrp.experiments.lineage import LineageEdge, LineageGraph
from aqrp.experiments.notes import ResearchNote
from aqrp.experiments.provenance import Actor, CodeVersion, EnvironmentFingerprint, Provenance
from aqrp.experiments.record import RESULT_ROLES, ResearchRecord
from aqrp.experiments.reproducibility import (
    RECORDED_COMPONENTS,
    REPRODUCIBILITY_NOTE,
    REQUIRED_COMPONENTS,
    ReproducibilityAssessment,
    RunManifest,
)
from aqrp.experiments.run import RunRecord
from aqrp.experiments.spec import CONFIGURATION_SECTIONS, ExperimentSpec
from aqrp.experiments.storage import FilesystemRecordStore, InMemoryRecordStore, RecordStore
from aqrp.experiments.tags import RESERVED_TAGS, check_tags, normalise_tags
from aqrp.experiments.tracker import ExperimentTracker

__all__ = [
    "COMPARISON_NOTE",
    "CONFIGURATION_SECTIONS",
    "DEFAULT_CACHE_ENTRIES",
    "RECORDED_COMPONENTS",
    "RECORDING_ENGINE_VERSION",
    "RECORD_SCHEMA_VERSION",
    "REPRODUCIBILITY_NOTE",
    "REQUIRED_COMPONENTS",
    "RESERVED_TAGS",
    "RESULT_ROLES",
    "SUPPORTED_SCHEMA_VERSIONS",
    "TRANSITIONS",
    "Actor",
    "ActorKind",
    "ArtifactRecord",
    "ArtifactRegistry",
    "ArtifactType",
    "CodeVersion",
    "DerivationReason",
    "DifferenceKind",
    "DuplicateRecordError",
    "EnvironmentFingerprint",
    "ExperimentComparison",
    "ExperimentSpec",
    "ExperimentSpecError",
    "ExperimentTracker",
    "ExperimentsError",
    "FieldDifference",
    "FilesystemRecordStore",
    "ImmutableRecordError",
    "InMemoryRecordStore",
    "IntegrityIssue",
    "IntegrityIssueKind",
    "IntegrityReport",
    "IntegrityViolationError",
    "LifecycleTransition",
    "LifecycleTransitionError",
    "LineageEdge",
    "LineageError",
    "LineageGraph",
    "LookupCache",
    "NoteType",
    "Provenance",
    "RecordKind",
    "RecordNotFoundError",
    "RecordStorageError",
    "RecordStore",
    "ReproducibilityAssessment",
    "ReproducibilityLevel",
    "ResearchNote",
    "ResearchRecord",
    "RunLifecycle",
    "RunManifest",
    "RunRecord",
    "RunState",
    "artifact_identity",
    "as_port_record",
    "check_tags",
    "compare_experiments",
    "compare_records",
    "compare_runs",
    "content_digest",
    "diff_payload",
    "experiment_identity",
    "experiment_version_identity",
    "normalise_tags",
    "note_identity",
    "permitted_transitions",
    "record_identity",
    "run_identity",
    "to_experiment_status",
    "to_run_status",
    "verify_archive",
    "verify_artifact",
    "verify_lineage",
    "verify_record",
    "verify_run",
]
