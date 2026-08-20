"""Typed failures the recording layer raises.

Eight kinds, separated because the correct response to each differs and because
one exception type for all eight would make a caller's typo indistinguishable
from a corrupted archive.

**The specification is wrong.** An experiment with no objective, a run naming an
experiment version that does not exist, an artefact whose content is not
canonically serialisable. :class:`ExperimentSpecError`, raised at construction,
because a specification reaches every identifier derived from it and one that
cannot be resolved would produce a record claiming to describe a study that does
not exist.

**A finalised record was asked to change.** :class:`ImmutableRecordError`. Its own
type because it is the module's central promise being enforced rather than a
programming mistake, and because the correct response is to create a new version -
which the message says.

**A lifecycle transition is not permitted.** :class:`LifecycleTransitionError`,
carrying the state the run is in, the state that was asked for and the transitions
that *are* available. Raised rather than logged: a failed run that was allowed to
become completed is the one corruption nothing downstream can detect.

**A lineage edge would create a cycle, or names something absent.**
:class:`LineageError`, with the path that closes the loop in its context. A record
cannot descend from itself, and an archive that permitted it would make ancestor
traversal non-terminating - which is to say, would make the archive unreadable at
exactly the moment somebody audits it.

**Verification found the archive untrue.** :class:`IntegrityViolationError`,
raised only when a caller asked for strictness; the default is to *return* an
:class:`~aqrp.experiments.integrity.IntegrityReport`, because a verification pass
that stops at the first problem cannot tell you how bad things are.

**A record is missing.** :class:`RecordNotFoundError`, a subclass of the
platform's :class:`~aqrp.core.errors.NotFoundError` so that a caller catching the
general kind still catches this.

**A record already exists with different content.**
:class:`DuplicateRecordError`, a subclass of the platform's
:class:`~aqrp.core.errors.DuplicateRegistrationError`. Storing the *same* content
under the same identifier again is not an error - identity is content-derived, so
it is a no-op - and only a collision with *different* content is reported.

**Storage refused.** :class:`RecordStorageError`, for a backing store that could
not read or write. Distinct from corruption: an unreadable disk is an operational
problem, and a record whose digest does not match is a research problem.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError, PlatformError

__all__ = [
    "DuplicateRecordError",
    "ExperimentSpecError",
    "ExperimentsError",
    "ImmutableRecordError",
    "IntegrityViolationError",
    "LifecycleTransitionError",
    "LineageError",
    "RecordNotFoundError",
    "RecordStorageError",
]


class ExperimentsError(PlatformError):
    """Base class for every failure originating in the recording layer."""


class ExperimentSpecError(ExperimentsError):
    """A specification cannot be turned into a record.

    An experiment with an empty objective, a run whose attempt number is negative,
    an artefact payload containing something JSON cannot represent, a note with no
    subject. Raised where the value is built rather than where it is stored,
    because a malformed specification discovered at store time has already been
    fingerprinted and possibly quoted.
    """


class ImmutableRecordError(ExperimentsError):
    """A finalised record was asked to change.

    Raised by every mutating path on a finalised
    :class:`~aqrp.experiments.record.ResearchRecord`, and by a store asked to
    overwrite one. The remedy is never to force the write; it is
    :meth:`~aqrp.experiments.record.ResearchRecord.revise`, which produces a new
    version that names the one it supersedes and leaves the original exactly as it
    was.
    """


class LifecycleTransitionError(ExperimentsError):
    """A run was asked to move somewhere the transition table does not permit.

    Carries the current state, the requested state and the permitted set. The
    table is small and total: every state names exactly what it may become, the
    five terminal states name nothing, and ``COMPLETED`` is reachable only from
    ``RUNNING``.
    """


class LineageError(ExperimentsError):
    """A lineage edge cannot be recorded.

    A parent that does not exist, an edge from a record to itself, or an edge that
    would close a cycle - the offending path is in the context. Lineage is a
    directed acyclic graph by construction rather than by convention, because
    ancestor and descendant traversal are the two operations an audit performs
    first.
    """


class IntegrityViolationError(ExperimentsError):
    """Verification found the archive untrue, and the caller asked to be stopped.

    Only raised from a strict verification. The default returns a report listing
    every issue, because the first problem found is rarely the worst one and a
    caller deciding what to do needs the whole picture. Nothing in this module
    repairs what verification finds.
    """


class RecordNotFoundError(NotFoundError, ExperimentsError):
    """A requested record is not in the store."""


class DuplicateRecordError(DuplicateRegistrationError, ExperimentsError):
    """An identifier is already held by a record with different content.

    Not raised when the same content is stored twice: identifiers here are derived
    from content, so a repeat store of an identical record is a no-op by
    definition. This exception means two different things claim one identity,
    which is either a digest collision or - far more likely - an identifier that
    was constructed rather than derived.
    """


class RecordStorageError(ExperimentsError):
    """A backing store could not complete an operation.

    An unwritable directory, a file that vanished between listing and reading, a
    payload that could not be encoded. Deliberately distinct from corruption: this
    is an operational failure, and a record whose digest does not match its content
    is a research failure.
    """
