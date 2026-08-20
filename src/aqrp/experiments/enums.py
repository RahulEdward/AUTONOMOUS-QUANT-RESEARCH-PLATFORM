"""The closed vocabularies a research record is written in.

Nine enumerations. Each one names a distinction a reader of the archive has to be
able to make years later, from the record alone, with nobody left to ask.

Four absences are as deliberate as the members.

**There is no ``BEST``, no ``PROMISING`` and no ``PROFITABLE``.** Not in the run
states, not in the artefact types, not in the note types, and nowhere a tag is
derived. This module records what a study did; it never forms an opinion about
what the study found, and a vocabulary that could express one would be filled in
automatically by the first caller who wanted a leaderboard.

**There is no ``AUTO``.** Not for the lifecycle, not for the derivation reason,
not for the reproducibility level. Every one of those is asserted by a caller or
computed from what is present, never guessed.

**``COMPLETED`` is not reachable from ``FAILED`` or ``INVALID``.** The transition
table is the whole defence against the single most damaging thing that can happen
to a research archive: a run that broke, was re-recorded, and now reads as if it
worked.

**``PARTIAL`` is terminal.** A run that produced some of its outputs recorded
some of its outputs, and the honest ending for it is its own state - not
``COMPLETED`` with a caveat in a metadata field nobody reads.
"""

from __future__ import annotations

import enum

__all__ = [
    "ActorKind",
    "ArtifactType",
    "DerivationReason",
    "DifferenceKind",
    "IntegrityIssueKind",
    "NoteType",
    "RecordKind",
    "ReproducibilityLevel",
    "RunState",
]


class RunState(enum.StrEnum):
    """Where one execution of an experiment stands.

    Seven states rather than the five
    :class:`~aqrp.domain.enums.ExperimentStatus` offers, because two distinctions
    this module has to make are not expressible there: a run whose *inputs* were
    unusable is not the same as a run whose *execution* broke, and a run that
    produced half its outputs is not a run that produced none.

    The platform-wide vocabulary is deliberately left alone rather than widened -
    it is owned by a completed module, and the mapping between the two is
    explicit in :mod:`aqrp.experiments.bridge`.
    """

    CREATED = "created"
    """Recorded, with its specification fixed, and not yet started."""

    RUNNING = "running"
    """Started. The only non-terminal state a run can be in after ``CREATED``."""

    COMPLETED = "completed"
    """Finished, having produced every output it declared. Reachable only from
    ``RUNNING``, and from nothing else, ever."""

    FAILED = "failed"
    """Started and broke. The reason is recorded on the transition."""

    INVALID = "invalid"
    """Refused rather than broken: an input the run could not accept, a gate it
    did not satisfy, an envelope that was incomplete. Distinct from ``FAILED``
    because the correct response differs - a failure is retried, an invalid run
    is re-specified - and because a study whose runs were mostly refused for bad
    inputs is a different study from one whose runs mostly crashed."""

    CANCELLED = "cancelled"
    """Stopped deliberately, before it could reach a natural end."""

    PARTIAL = "partial"
    """Ended having produced some of its declared outputs and not the rest. A
    terminal state in its own right: whatever it produced is real and is
    recorded, and calling it ``COMPLETED`` would put an incomplete result into
    the archive under the one label that means nothing is missing."""

    @property
    def is_terminal(self) -> bool:
        """Return whether the run will not progress further.

        Returns:
            ``True`` for everything but ``CREATED`` and ``RUNNING``.

        Example:
            >>> RunState.PARTIAL.is_terminal
            True
            >>> RunState.RUNNING.is_terminal
            False
        """
        return self not in {RunState.CREATED, RunState.RUNNING}

    @property
    def is_complete(self) -> bool:
        """Return whether the run produced everything it declared.

        Returns:
            ``True`` only for ``COMPLETED``. Deliberately not a judgement about
            the *result* - a completed run may have recorded a loss, and this
            says nothing about that.
        """
        return self is RunState.COMPLETED

    @property
    def requires_reason(self) -> bool:
        """Return whether a transition into this state must carry an explanation.

        Returns:
            ``True`` for every ending but ``COMPLETED``. An unexplained failure in
            a research archive is indistinguishable from a lost result, and the
            distinction cannot be recovered later.
        """
        return self in {
            RunState.FAILED,
            RunState.INVALID,
            RunState.CANCELLED,
            RunState.PARTIAL,
        }


class ArtifactType(enum.StrEnum):
    """What kind of thing a recorded artefact is.

    A closed vocabulary rather than a free string, because the type is part of the
    artefact's identity and a typo would silently create a second category. The
    members name the outputs the modules below this one actually produce, plus one
    escape hatch that is honest about being one.
    """

    DATASET_MANIFEST = "dataset_manifest"
    """A Module 017 dataset's manifest: universe, coverage, splits, fingerprint."""

    VALIDATION_REPORT = "validation_report"
    """A Module 018 report on whether a dataset can be trusted for a purpose."""

    BACKTEST_RESULT = "backtest_result"
    """A Module 013/014/015 evaluation: the run of one strategy over one series."""

    PERFORMANCE_RESULT = "performance_result"
    """A Module 019 measurement of a completed result."""

    ROBUSTNESS_RESULT = "robustness_result"
    """A Module 020 report on how a result held up under declared perturbations."""

    OPTIMIZATION_RESULT = "optimization_result"
    """A Module 021 search record: every candidate, the selection, the trial
    count. Recorded here; never produced here, and never requested here."""

    CONFIGURATION_SNAPSHOT = "configuration_snapshot"
    """The resolved configuration a run executed under, frozen at record time."""

    RESEARCH_NOTE = "research_note"
    """A written note - hypothesis, observation, limitation - as an artefact, so
    that prose participates in lineage exactly as numbers do."""

    LOG = "log"
    """A captured log stream, recorded as content rather than as a file path."""

    GENERIC = "generic"
    """Structured content that is none of the above. Deliberately last and
    deliberately unhelpful as a label: an archive of ``GENERIC`` artefacts is an
    archive nobody can query, and the fix is a new member here."""


class NoteType(enum.StrEnum):
    """What a written research note is doing.

    Seven kinds, separated because a hypothesis stated before a run and an
    interpretation written after one are different evidence, and a rejection
    reason is the single most valuable note in the archive - it is the only record
    of the lines of enquiry that were closed.
    """

    HYPOTHESIS = "hypothesis"
    """What the researcher expected, ideally written before the run."""

    OBSERVATION = "observation"
    """Something seen in the outputs, stated without inference."""

    INTERPRETATION = "interpretation"
    """What the observer takes the observation to mean. Always a person's claim,
    never derived from a metric by this module."""

    LIMITATION = "limitation"
    """Something the evidence cannot support, stated on the record."""

    DECISION = "decision"
    """What was decided, and by whom."""

    REJECTION_REASON = "rejection_reason"
    """Why a line of enquiry was closed. Recorded rather than deleted, because an
    archive that keeps only what was pursued cannot be audited for the survivorship
    bias in what was not."""

    FOLLOW_UP = "follow_up"
    """Work the note's author believes should happen next. A statement of intent
    by a person - this module never generates one, and nothing acts on it."""


class ReproducibilityLevel(enum.StrEnum):
    """How completely a recorded run could be set up again.

    Three levels and no fourth. In particular there is no level meaning "probably
    fine": the whole value of the assessment is that ``EXACT`` is unavailable
    unless every required component is present.
    """

    EXACT = "exact"
    """Every required component of the envelope is recorded. A caller has
    everything this module knows how to demand in order to reconstruct the
    inputs. It is a statement about the *record*, not a promise about the world:
    a vendor that revises history still revises it."""

    PARTIAL = "partial"
    """Some required components are recorded and some are missing. The missing
    ones are named, always, because "partial" without the list is a shrug."""

    UNKNOWN = "unknown"
    """No required component is recorded. Distinguished from ``PARTIAL`` because a
    run with nothing recorded and a run with one field missing call for different
    responses, and collapsing them flatters the first."""


class DerivationReason(enum.StrEnum):
    """Why one record descends from another.

    Lineage without a reason is a graph of arrows nobody can read. Every edge
    carries one of these, and the vocabulary is closed so that two people
    recording the same relationship record it the same way.
    """

    PRODUCED = "produced"
    """The parent's execution emitted the child. Experiment to run, run to
    result."""

    DERIVED = "derived"
    """The child was computed from the parent's content by some transformation."""

    MEASURED = "measured"
    """The child is a measurement of the parent - a performance result over a
    backtest result."""

    VALIDATED = "validated"
    """The child is a judgement about whether the parent can be trusted."""

    PERTURBED = "perturbed"
    """The child is the parent re-evaluated under a declared perturbation."""

    SEARCHED = "searched"
    """The child was one of the candidates a parent search recorded, or the
    parent search is what a child run was created from."""

    CONFIGURED = "configured"
    """The parent is the configuration the child ran under."""

    ANNOTATED = "annotated"
    """The child is a note about the parent."""

    SUPERSEDED = "superseded"
    """The child is a later version of the parent. The parent is not deleted and
    not edited; it stays exactly as it was, and this edge is how the archive says
    which one is current *when asked*."""


class RecordKind(enum.StrEnum):
    """Which register a stored identifier belongs to.

    Used by identifier lookup, which has to answer "what is this string?" without
    guessing from its prefix.
    """

    EXPERIMENT = "experiment"
    RUN = "run"
    ARTIFACT = "artifact"
    NOTE = "note"
    RECORD = "record"


class DifferenceKind(enum.StrEnum):
    """How two compared records differ at one path.

    Three kinds, and no fourth meaning "better". A comparison in this module
    describes; it does not judge, and there is nowhere to put a verdict.
    """

    ADDED = "added"
    """Present on the right and absent on the left."""

    REMOVED = "removed"
    """Present on the left and absent on the right."""

    CHANGED = "changed"
    """Present on both with different values."""


class IntegrityIssueKind(enum.StrEnum):
    """What verification found wrong.

    Every member is a way a research archive can be quietly untrue. None of them
    is repaired by this module: a corrupted record is reported and left exactly as
    it was found, because silently rewriting research history is a worse failure
    than the corruption.
    """

    CONTENT_DIGEST_MISMATCH = "content_digest_mismatch"
    """A record's stored digest is not the digest of its content."""

    IDENTITY_MISMATCH = "identity_mismatch"
    """A record's identifier is not the identifier its content derives."""

    SCHEMA_VERSION_MISMATCH = "schema_version_mismatch"
    """A record was written under a schema version this build does not know."""

    MISSING_PARENT = "missing_parent"
    """A record names a parent the store does not hold."""

    MISSING_DEPENDENCY = "missing_dependency"
    """A record names an input artefact, run or experiment that is absent."""

    LINEAGE_CYCLE = "lineage_cycle"
    """The lineage graph contains a cycle. A record cannot descend from itself."""

    ORPHAN_RECORD = "orphan_record"
    """A record that should descend from something descends from nothing."""

    INVALID_TRANSITION = "invalid_transition"
    """A recorded lifecycle transition is not one the table permits."""

    IMMUTABILITY_VIOLATION = "immutability_violation"
    """A finalised record's content differs from what was finalised."""

    DUPLICATE_IDENTITY = "duplicate_identity"
    """One identifier is held by two records with different content."""

    UNREADABLE_RECORD = "unreadable_record"
    """A stored record could not be decoded at all."""


class ActorKind(enum.StrEnum):
    """Who or what caused a recorded transition.

    Metadata, never identity. Recorded because "the run was cancelled" and "the
    run was cancelled by the scheduler at its budget limit" are different facts.
    """

    HUMAN = "human"
    SYSTEM = "system"
    MODULE = "module"
    UNKNOWN = "unknown"
    """The honest value when nobody said. Never inferred from anything else."""
