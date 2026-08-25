"""The boundary, enforced by a machine rather than promised by a docstring.

Module 026 remembers and recalls; it does not decide anything. Every other file in
this package is written to honour that. This one checks it, at five moments, and
raises the relevant typed error when it does not hold.

**At grounding time.** :func:`check_grounding` refuses a move to ``OBSERVED`` that
nobody witnessed. §2 of this module's contract says an inference must never
silently become an observation; the store calls this on every write, so the
sentence is enforced rather than asserted. It is the single most important check
in the package, because the content of an observed failure and an inferred failure
can be word for word identical and the grounding is the only thing separating
them.

**At classification time.** :func:`check_classification_is_declared` refuses a
stored document with no memory type. §4 says classification must be explicit or
supplied by a caller, and there is no function anywhere in this package that reads
content and returns a type. On the construction path the requirement is met by the
field having no default; on the import path - where a document arrives from
outside and a missing field would otherwise be filled in - it is met here.

**At content time.** :func:`check_content_is_data` refuses memory content that is
not plain data. §23 forbids deserialising anything executable, and the
canonical-JSON check in :mod:`aqrp.memory.identity` already stops most of it; this
walks the structure and names what it found, so a caller who tried to store a
callable gets told which key it was under rather than a serialisation error thirty
frames down.

**At query time.** :func:`check_ordering_is_declared` refuses an ordering that is
not made of :class:`~aqrp.memory.enums.MemorySortField` members. Every member is a
field the record carries, so an ordering built from them can never be a relevance
score - and an ordering that arrived as free-form strings could be anything,
including one computed from the question.

**At import time, on demand.** :func:`verify_no_inference_surface` walks this
package's own public names - every export, and every public member of every
exported class - and refuses any that claims a forbidden capability. It is what
makes the guarantee testable rather than aspirational: it fails if somebody adds
``rank_by_relevance`` or ``embed_memory`` to this package in two years' time. A
guard that has never been observed to fail is not known to be a guard, so
:func:`verify_no_inference_surface` accepts an explicit list of names precisely so
it can be shown to fail.

**What is forbidden, and why each one.**

*Embeddings, vector search, semantic similarity, learned relevance.* §26 forbids
all four by name. They share one property that matters more than their
implementation: each turns "what does the platform remember about X?" into a
judgement about what X *means*, made by a model nobody recorded, whose answer
changes when the model changes. A recall layer that could do it would hand two
callers asking the same question two different sets of memories, and neither would
know.

*Ranking, scoring and "most useful memory".* §15 requires ordering to be
explicitly requested and forbids inventing a relevance score. An automatic one is
an ordering the caller did not choose, and it decides which of two conflicting
memories a reader sees first - which is §19's prohibition arriving through the
back door.

*Automatic classification and automatic summarisation.* §§4, 10 and 26. Both write
into a record on the author's behalf, and a memory type or a summary nobody wrote
is indistinguishable afterwards from one somebody did. It is worse here than in a
knowledge base: a summary is what a later reader actually reads, and one the
machine wrote would be quoted as though a person had.

*Deciding a conflict, computing a truth or confidence score, weighing evidence.*
§19. The engine holds both memories, both provenances and both contexts; the
judgement belongs to whoever produced the evidence.

*Deciding what to remember or what to forget.* §8 forbids an implicit "the model
decides what to remember" policy, and it is the failure this whole package is
shaped against. Eviction is deterministic from a declared priority, a declared
sequence and an identity; expiry is deterministic from a declared policy and
supplied state. Nothing anywhere chooses.

*Automatic lesson, hypothesis, conclusion, strategy or parameter generation, model
training, optimisation, autonomous loops.* §§21 and 26. None of them belongs in a
state layer, and the architecture contract forbids the imports that would make them
reachable - see the ``memory-remembers-and-does-not-decide`` boundary in
``architecture.yaml``.

**One name is permitted that looks forbidden.** §3 requires memory to carry
"confidence/quality metadata where explicitly supplied", so
:attr:`~aqrp.memory.item.MemoryVersion.stated_confidence` exists. It is caller
text, stored verbatim, never parsed and never ordered by, and it is named in
:data:`PERMITTED_NAMES` so the fragment check can stay blunt everywhere else.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.memory.enums import MemoryGrounding, MemorySortField, MemoryType
from aqrp.memory.errors import ForbiddenCapabilityError, GroundingError, MemorySpecError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "JUDGEMENT_LAYER",
    "PERMITTED_NAMES",
    "check_classification_is_declared",
    "check_content_is_data",
    "check_grounding",
    "check_ordering_is_declared",
    "verify_no_inference_surface",
]

#: Where a judgement about what a memory means belongs, named as a constant so that
#: every refusal can point somewhere rather than merely saying no.
JUDGEMENT_LAYER: Final[str] = "the research or agent layer that produced the memory"

#: Every capability this module refuses to have, as an operator sees them. The
#: machine-readable form of §§2, 4, 8, 10, 15, 19, 21 and 26 of the module's
#: contract; each entry is quoted back in the error when something asks for one.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "embedding or vector search over memories",
    "semantic similarity between memories",
    "learned or automatic relevance scoring",
    "ranking, scoring or ordering by computed usefulness",
    "deciding which of two conflicting memories is correct",
    "computing a truth, confidence or credibility score",
    "weighing evidence for or against a memory",
    "automatically classifying a memory by reading its content",
    "automatically summarising a memory or an episode",
    "automatically drawing a lesson or a conclusion",
    "automatically closing an unresolved question",
    "deciding what to remember or what to forget",
    "turning an inference into an observation",
    "inferring profitability or general validity from a success memory",
    "generating a hypothesis, research plan or next investigation",
    "generating a trading strategy or parameter set",
    "optimising, searching or selecting a best candidate",
    "training or fitting a model",
    "running an autonomous research loop",
)

#: The names this package is allowed to expose despite matching a forbidden
#: fragment, each with the clause of the contract that requires it.
#:
#: There is exactly one, and it is checked before the fragment list so the fragment
#: list can stay blunt. §3 requires a memory to carry confidence or quality
#: metadata *where explicitly supplied*, and
#: :attr:`~aqrp.memory.item.MemoryVersion.stated_confidence` is that field. It is
#: stored as **text**, not a number, which is the design decision that keeps it
#: honest: a float invites arithmetic, a comparison and eventually a threshold,
#: whereas "high - but one run only" can be read and cannot be averaged.
PERMITTED_NAMES: Final[frozenset[str]] = frozenset({"stated_confidence"})

#: Name fragments that claim a forbidden capability. Checked against this package's
#: own public surface by :func:`verify_no_inference_surface`.
#:
#: Deliberately blunt, and deliberately chosen not to collide with the vocabulary
#: this module legitimately uses. ``summary`` is a field a person writes and is not
#: matched; ``summarise`` and ``auto_summar`` are. ``duplicate_key`` is a grouping
#: key and is not matched; ``merge_duplicates`` would be. ``recall`` is what this
#: module does and is not matched; ``recall_best`` would be. A fragment list
#: produces false positives - a function honestly called
#: ``describe_ranking_supplied_by_the_caller`` would trip it - and that is the right
#: trade: the cost of a false positive is renaming a function, and the cost of a
#: false negative is a judgement this layer made that nobody can attribute.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "auto_classif",
    "auto_summar",
    "auto_tag",
    "autotag",
    "bayesian",
    "best_",
    "_best",
    "classify",
    "cluster",
    "confidence",
    "credibility",
    "decide_",
    "embed_",
    "embedding",
    "forget_stale",
    "generate_conclusion",
    "generate_hypothesis",
    "generate_lesson",
    "generate_parameter",
    "generate_plan",
    "generate_strategy",
    "importance",
    "infer_",
    "learned_",
    "llm",
    "merge_duplicates",
    "most_useful",
    "nearest_neighbour",
    "optimal",
    "optimise",
    "optimize",
    "pick_best",
    "profitab",
    "rank_",
    "_rank",
    "recommend",
    "relevance",
    "resolve_conflict",
    "score_",
    "_score",
    "select_best",
    "semantic_search",
    "similarity",
    "summarise",
    "summarize",
    "train_",
    "trustworthiness",
    "truth_score",
    "usefulness",
    "vector_search",
    "weigh_evidence",
    "winner",
    "what_to_remember",
)


def check_grounding(
    *,
    previous: MemoryGrounding | None,
    proposed: MemoryGrounding,
    author: str,
    source_ids: Sequence[str] = (),
) -> MemoryGrounding:
    """Refuse a grounding that nobody witnessed.

    §2 of the contract: never silently turn an inference into an observation.
    Nothing in this package computes a grounding - there is no code path that
    could - so the remaining risk is a caller writing ``OBSERVED`` in without
    saying what was observed or who is asserting it, which would produce a memory
    that reads as first-hand and cannot be traced to anybody.

    Args:
        previous: The grounding the parent version carried, or ``None`` for a first
            recording.
        proposed: The grounding the new recording claims.
        author: Who is asserting it.
        source_ids: What was observed, as source identifiers.

    Returns:
        The proposed grounding, unchanged. Nothing is coerced, downgraded or
        defaulted: a grounding this function quietly rewrote would be a grounding
        the caller did not record.

    Raises:
        GroundingError: If ``OBSERVED`` is claimed with no author or no source, or
            if a non-observed parent would become ``OBSERVED`` without both. The
            second case is the substantive one: restating an inference more
            confidently is exactly how an inference becomes an observation in an
            archive nobody is watching.

    Example:
        >>> check_grounding(
        ...     previous=None,
        ...     proposed=MemoryGrounding.OBSERVED,
        ...     author="rk",
        ...     source_ids=["ms-1"],
        ... )
        <MemoryGrounding.OBSERVED: 'observed'>
        >>> check_grounding(
        ...     previous=MemoryGrounding.INFERRED,
        ...     proposed=MemoryGrounding.OBSERVED,
        ...     author="rk",
        ... )
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.GroundingError: a memory does not become observed...
    """
    if not proposed.requires_witness:
        return proposed
    if author.strip() and tuple(source_ids):
        return proposed
    message = (
        "a memory does not become observed because somebody restated it; an "
        "observation names what was observed and who is asserting it"
    )
    raise GroundingError(
        message,
        context={
            "previous": previous.value if previous is not None else "",
            "proposed": proposed.value,
            "author": author,
            "sources": list(source_ids),
            "judgement_belongs_to": JUDGEMENT_LAYER,
        },
    )


def check_classification_is_declared(payload: Mapping[str, Any], *, record: str) -> str:
    """Refuse a stored document whose memory type nobody declared.

    §4 of the contract: do not automatically classify arbitrary text;
    classification must be explicit or supplied by a caller. On the construction
    path that is met by :attr:`~aqrp.memory.item.MemoryItem.memory_type` having no
    default. This is the import path, where a document arrives from outside and an
    absent field would otherwise be filled in with whatever seemed reasonable.

    Args:
        payload: The stored document.
        record: The record kind, for the error message.

    Returns:
        The declared type, as its stored string.

    Raises:
        MemorySpecError: If the field is absent or blank. Refused rather than
            defaulted: this module has no way to tell a lesson from a question
            except by being told, and a default would be a classification nobody
            made and nobody can be asked about.

    Example:
        >>> check_classification_is_declared({"memory_type": "lesson"}, record="item")
        'lesson'
        >>> check_classification_is_declared({}, record="item")
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.MemorySpecError: a stored memory declares its type...
    """
    declared = str(payload.get("memory_type", "") or "").strip()
    if not declared:
        message = (
            "a stored memory declares its type; this module never reads content to "
            "decide what kind of memory it is"
        )
        raise MemorySpecError(
            message,
            context={
                "record": record,
                "known": [member.value for member in MemoryType],
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return declared


def check_content_is_data(content: Any, *, path: str = "content") -> Any:
    """Refuse memory content that is not plain data.

    §23 of the contract: never deserialise executable objects. The canonical JSON
    check every identifier passes through already refuses anything JSON cannot
    represent; this exists so the refusal happens at the offending key, with the
    key named, rather than as a serialisation failure a caller has to go looking
    for.

    Args:
        content: The value to check.
        path: The dotted path reached so far, used in the error message.

    Returns:
        The value, unchanged.

    Raises:
        ForbiddenCapabilityError: If any part of the structure is not a string,
            number, boolean, ``None``, list or string-keyed mapping.

    Example:
        >>> check_content_is_data({"tried": "purged k-fold", "folds": [1, 2]})
        {'tried': 'purged k-fold', 'folds': [1, 2]}
        >>> check_content_is_data({"callback": len})
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.ForbiddenCapabilityError: memory content is data...
    """
    if content is None or isinstance(content, str | int | float | bool):
        return content
    if isinstance(content, dict):
        for key, value in content.items():
            if not isinstance(key, str):
                message = "memory content is data; a mapping key must be a string"
                raise ForbiddenCapabilityError(
                    message, context={"path": path, "key_type": type(key).__name__}
                )
            check_content_is_data(value, path=f"{path}.{key}")
        return content
    if isinstance(content, list | tuple):
        for position, value in enumerate(content):
            check_content_is_data(value, path=f"{path}[{position}]")
        return content
    message = (
        "memory content is data, never something that could later be called, imported or evaluated"
    )
    raise ForbiddenCapabilityError(
        message,
        context={
            "path": path,
            "type": type(content).__name__,
            "forbidden": list(FORBIDDEN_CAPABILITIES),
        },
    )


def check_ordering_is_declared(order_by: Sequence[Any]) -> tuple[MemorySortField, ...]:
    """Refuse an ordering that is not made of fields the record carries.

    Args:
        order_by: The ordering a caller supplied.

    Returns:
        The ordering as :class:`~aqrp.memory.enums.MemorySortField` members.

    Raises:
        ForbiddenCapabilityError: If any element is not a member. Every member is a
            field a stored version actually carries, so an ordering built from them
            cannot be a relevance score; an ordering that arrived as free-form
            strings could be anything, including one computed from the question
            that was asked.

    Example:
        >>> check_ordering_is_declared([MemorySortField.SEQUENCE])
        (<MemorySortField.SEQUENCE: 'sequence'>,)
        >>> check_ordering_is_declared(["relevance"])
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.ForbiddenCapabilityError: a retrieval orders by fields...
    """
    declared: list[MemorySortField] = []
    for name in order_by:
        if isinstance(name, MemorySortField):
            declared.append(name)
            continue
        message = (
            "a retrieval orders by fields the record carries; this module computes "
            "no relevance and has no order of its own to offer"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "supplied": str(name),
                "known": [field.value for field in MemorySortField],
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return tuple(declared)


def verify_no_inference_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a name that claims to decide.

    Walks :mod:`aqrp.memory`'s public surface and checks every exported name - and
    every public member of every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`, skipping the one entry in
    :data:`PERMITTED_NAMES`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which is
            what a caller wants; supplied explicitly by anything proving the check
            can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_inference_surface()
        >>> len(inspected) > 100
        True
        >>> verify_no_inference_surface(["rank_by_relevance"])
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.ForbiddenCapabilityError: this package exposes a name...
        >>> verify_no_inference_surface(["stated_confidence"])
        ('stated_confidence',)
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        if name in PERMITTED_NAMES or name.rsplit(".", 1)[-1] in PERMITTED_NAMES:
            continue
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 026 "
                    "does not have; remembering something is not deciding it"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "judgement_belongs_to": JUDGEMENT_LAYER,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, members included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its
        public members too, because a forbidden capability is at least as likely to
        arrive as ``MemoryStore.rank_versions`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is
    # self-inspection - the package reading its own public surface - and not a
    # dependency: a static `import aqrp.memory` here would make `guard` depend on
    # the package `__init__` that imports `guard`, which is a real cycle rather than
    # an apparent one.
    package = importlib.import_module("aqrp.memory")
    found: set[str] = set()
    for name in getattr(package, "__all__", ()):
        found.add(name)
        value = getattr(package, name, None)
        if inspect.isclass(value):
            found.update(
                f"{name}.{member}"
                for member, _ in inspect.getmembers(value)
                if not member.startswith("_")
            )
    return found
