"""Which record this is, derived from its content alone.

Every identifier in this module is a digest of the thing it names. Nothing else
goes in - not the clock, not a random token, not the process that happened to
write it, not the machine it was written on. Two people recording the same
experiment on two continents in two years derive the same identifier, and that is
the property the whole archive rests on: without it, "have we run this already?"
is unanswerable and every duplicate looks like a new trial.

**Six registers, each answering a question somebody actually asks.**

``ExperimentId`` - "which question?" The research objective and the hypothesis,
and nothing else. Deliberately coarse: every run performed to answer one question
shares it, which is what makes "show me everything we tried on this" a lookup
rather than a search. Prefix ``xp-``.

``ExperimentVersion`` - "under which specification?" The question, plus every
configuration the study was specified with - dataset, strategy, parameters,
execution, portfolio, statistics, robustness, optimisation, seed, code, packages,
environment, dependencies, input artefacts - plus the revision ordinal and the
version it supersedes. Change any of them and you have a new version, never an
edited one. Prefix ``xv-``.

``RunId`` - "which execution?" The experiment version, the attempt ordinal the
caller declared, and the identifiers of the artefacts the run was given. Two
executions of an identical specification are distinguished by the attempt and by
nothing else - which means a caller who wants two runs must say so, rather than
getting two by accident because the clock moved. Prefix ``rn-``.

``ArtifactId`` - "which output?" The type, the schema version, the content digest,
the producing module and version, and the parents. Identical content recorded
twice is one artefact with one identifier stored once. Prefix ``af-``.

``RecordId`` - "which entry in the ledger?" The experiment, the version, the run
and the entry's own content. Prefix ``rc-``.

``NoteId`` - "which note?" The type, the subject it is attached to, the body, the
author and the sequence ordinal. Prefix ``nt-``.

**Time is metadata everywhere and identity nowhere.** Records carry timestamps
because a reader wants to know a result is four months old. No timestamp reaches
a digest, so an identifier can be computed before the thing it names exists -
which is exactly when a caller needs it, to ask whether the work is already done.

**A digest never covers a tag or a free-form metadata field.** Those are how a
record is *found*, not what it *is*; folding them in would mean adding a label to
an experiment created a second experiment.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.experiments.errors import ExperimentSpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ARTIFACT_ID_PREFIX",
    "EXPERIMENT_ID_PREFIX",
    "EXPERIMENT_VERSION_PREFIX",
    "NOTE_ID_PREFIX",
    "RECORDING_ENGINE_VERSION",
    "RECORD_ID_PREFIX",
    "RECORD_SCHEMA_VERSION",
    "RUN_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "artifact_identity",
    "canonical_payload",
    "content_digest",
    "experiment_identity",
    "experiment_version_identity",
    "note_identity",
    "record_identity",
    "run_identity",
]

#: The recording layer's own version. Bumped when a change to this package could
#: alter the identifier an unchanged input derives - a change to what a digest
#: covers, or to how a payload is canonicalised. It is inside every identifier, so
#: a record written by a different recorder is never mistaken for one written by
#: this. A change that alters only rendering does not bump it.
RECORDING_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every public record. Serialised documents carry
#: it so that a reader five years from now knows which shape it is holding, and
#: verification reports a document written under a version this build does not
#: know rather than guessing at it.
RECORD_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. A single entry today; the tuple
#: exists so that adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (RECORD_SCHEMA_VERSION,)

#: Prefix on every research-question identifier.
EXPERIMENT_ID_PREFIX: Final[str] = "xp-"

#: Prefix on every experiment-specification identifier.
EXPERIMENT_VERSION_PREFIX: Final[str] = "xv-"

#: Prefix on every run identifier.
RUN_ID_PREFIX: Final[str] = "rn-"

#: Prefix on every artefact identifier.
ARTIFACT_ID_PREFIX: Final[str] = "af-"

#: Prefix on every ledger-entry identifier.
RECORD_ID_PREFIX: Final[str] = "rc-"

#: Prefix on every note identifier.
NOTE_ID_PREFIX: Final[str] = "nt-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this module fingerprints passes through here first. The check is
    a real serialisation rather than a type inspection, because the failure mode it
    prevents is subtle: an object that JSON cannot represent would otherwise be
    rendered by its ``repr``, which frequently embeds a memory address, which would
    make the identifier depend on where the object happened to live in RAM. That
    record would look perfectly normal and would never reproduce.

    Args:
        value: The candidate payload.
        field: Name used in the error message, so a caller knows which field of a
            large specification was the problem.

    Returns:
        The value, unchanged. Nothing is coerced: a payload that needs coercing is
        one whose recorded form would differ from the form the caller believes they
        recorded.

    Raises:
        ExperimentSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"b": 1, "a": [2, 3]})
        {'b': 1, 'a': [2, 3]}
    """
    try:
        canonical_json(value)
    except SerializationError as exc:
        message = "value is not canonically serialisable and cannot be recorded"
        raise ExperimentSpecError(
            message,
            context={"field": field, "type": type(value).__name__, "reason": str(exc)},
            cause=exc,
        ) from exc
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the digest of an artefact's or a record's content.

    Args:
        payload: Any canonically serialisable value.
        field: Name used if the value is not serialisable.

    Returns:
        The hex digest of the canonical JSON form. Key order, insertion order and
        the process that built the mapping are all irrelevant to it.

    Raises:
        ExperimentSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload that already includes the version.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier.
    """
    return f"{prefix}{hash_value({'recorder': RECORDING_ENGINE_VERSION, **payload})}"


def experiment_identity(*, objective: str, hypothesis: str) -> str:
    """Return the identifier of a research question.

    Args:
        objective: What the study is trying to find out.
        hypothesis: What the researcher expects, stated before the work.

    Returns:
        The identifier under the ``xp-`` prefix.

        Only these two fields reach it. That is deliberate and it is the coarsest
        identity in the module: every run, every parameter set and every dataset
        used to answer one question shares it, so the archive can be asked "what
        have we tried on this?" without knowing what was tried. The specification
        is identified separately by :func:`experiment_version_identity`.

    Example:
        >>> first = experiment_identity(objective="mean reversion in EURUSD", hypothesis="h")
        >>> first == experiment_identity(objective="mean reversion in EURUSD", hypothesis="h")
        True
        >>> first.startswith("xp-")
        True
    """
    return _digest(
        EXPERIMENT_ID_PREFIX,
        {"objective": objective, "hypothesis": hypothesis},
    )


def experiment_version_identity(
    experiment_id: str,
    configuration: Mapping[str, Any],
    *,
    revision: int,
    supersedes: str = "",
) -> str:
    """Return the identifier of one specification of a research question.

    Args:
        experiment_id: The question this specifies.
        configuration: Every configured component of the study - the dataset and
            its version, the strategy fingerprint, the parameters, the execution,
            portfolio, statistics, robustness and optimisation configurations, the
            seed, the code and package versions, the environment and dependency
            fingerprints, and the input artefact identifiers.
        revision: The revision ordinal, declared by the caller. Recorded and in the
            identity, so that a caller who deliberately re-specifies without
            changing anything still gets a distinct version - and so that a caller
            who changes nothing and declares nothing gets the same one back.
        supersedes: The version this replaces, when it replaces one. In the
            identity because a version reached by amending another is a different
            thing from an identical version specified from scratch, and the archive
            should be able to say which happened.

    Returns:
        The identifier under the ``xv-`` prefix.

    Raises:
        ExperimentSpecError: If the configuration is not canonically serialisable.
    """
    return _digest(
        EXPERIMENT_VERSION_PREFIX,
        {
            "experiment": experiment_id,
            "configuration": canonical_payload(configuration, field="configuration"),
            "revision": revision,
            "supersedes": supersedes,
        },
    )


def run_identity(
    experiment_version: str,
    *,
    attempt: int,
    input_artifact_ids: Sequence[str] = (),
) -> str:
    """Return the identifier of one execution.

    Args:
        experiment_version: The specification being executed.
        attempt: Which attempt this is, declared by the caller. This is the only
            thing that distinguishes two executions of an identical specification,
            and it is explicit on purpose: a clock in the identity would hand out a
            fresh run identifier every time a script was re-run, so an archive full
            of accidental duplicates would be indistinguishable from an archive of
            deliberate repeats - and the trial count is what every correction above
            this layer consumes.
        input_artifact_ids: Artefacts supplied to the run. Order-independent: the
            same inputs listed in another order are the same inputs.

    Returns:
        The identifier under the ``rn-`` prefix.
    """
    return _digest(
        RUN_ID_PREFIX,
        {
            "version": experiment_version,
            "attempt": attempt,
            "inputs": sorted(input_artifact_ids),
        },
    )


def artifact_identity(
    *,
    artifact_type: str,
    schema_version: str,
    digest: str,
    producer_module: str,
    producer_version: str,
    parent_artifact_ids: Sequence[str] = (),
) -> str:
    """Return the identifier of one recorded output.

    Args:
        artifact_type: The closed-vocabulary kind.
        schema_version: The version of the shape the content is in.
        digest: The content digest from :func:`content_digest`.
        producer_module: Which module produced it, for example ``optimization``.
        producer_version: That module's version.
        parent_artifact_ids: The artefacts it was derived from. Order-independent.

    Returns:
        The identifier under the ``af-`` prefix.

        Identical content recorded twice under the same type, schema, producer and
        parents is one artefact stored once. Content alone is *not* the identity:
        the same table of numbers emitted by a backtest and by a robustness pass
        means two different things, and an archive that merged them would report
        one measurement where two were taken.

    Example:
        >>> left = artifact_identity(
        ...     artifact_type="backtest_result",
        ...     schema_version="1.0.0",
        ...     digest=content_digest({"pnl": 1.0}),
        ...     producer_module="engine",
        ...     producer_version="1.0.0",
        ... )
        >>> right = artifact_identity(
        ...     artifact_type="backtest_result",
        ...     schema_version="1.0.0",
        ...     digest=content_digest({"pnl": 1.0}),
        ...     producer_module="engine",
        ...     producer_version="1.0.0",
        ... )
        >>> left == right
        True
    """
    return _digest(
        ARTIFACT_ID_PREFIX,
        {
            "type": artifact_type,
            "schema": schema_version,
            "digest": digest,
            "producer": producer_module,
            "producer_version": producer_version,
            "parents": sorted(parent_artifact_ids),
        },
    )


def record_identity(
    *,
    experiment_id: str,
    experiment_version: str,
    run_id: str,
    digest: str,
    version: int,
) -> str:
    """Return the identifier of one entry in the append-only ledger.

    Args:
        experiment_id: The question.
        experiment_version: The specification.
        run_id: The execution.
        digest: The digest of the entry's own content.
        version: The entry's version ordinal. A revision produces a new entry with
            the next ordinal and a new identifier; the previous entry is untouched.

    Returns:
        The identifier under the ``rc-`` prefix.
    """
    return _digest(
        RECORD_ID_PREFIX,
        {
            "experiment": experiment_id,
            "version_id": experiment_version,
            "run": run_id,
            "digest": digest,
            "version": version,
        },
    )


def note_identity(
    *,
    note_type: str,
    subject_id: str,
    body: str,
    author: str,
    sequence: int,
) -> str:
    """Return the identifier of one written note.

    Args:
        note_type: The closed-vocabulary kind.
        subject_id: The experiment, run or artefact the note is attached to. A note
            with no subject is refused where notes are built: an observation
            floating free of what was observed is not evidence.
        body: The note's text.
        author: Who wrote it.
        sequence: The ordinal within the subject, so that two identical sentences
            written by one author about one subject remain two notes.

    Returns:
        The identifier under the ``nt-`` prefix.
    """
    return _digest(
        NOTE_ID_PREFIX,
        {
            "type": note_type,
            "subject": subject_id,
            "body": body,
            "author": author,
            "sequence": sequence,
        },
    )
