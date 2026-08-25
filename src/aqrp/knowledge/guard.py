"""The boundary, enforced by a machine rather than promised by a docstring.

Module 025 stores and retrieves knowledge; it does not conclude anything. Every
other file in this package is written to honour that. This one checks it, at four
moments, and raises the relevant typed error when it does not hold.

**At write time.** :func:`check_quality_label` refuses a move to ``VERIFIED`` or
``DISPUTED`` that nobody signed. §17 of the contract says the knowledge base must
never automatically promote an item from unverified to verified; the store calls
this on every ``put_version``, so the sentence is enforced rather than asserted.

**At content time.** :func:`check_content_is_data` refuses knowledge content that
is not plain data. §18 forbids storing anything that could be executed later, and
the canonical-JSON check in :mod:`aqrp.knowledge.identity` already stops most of
it; this walks the structure and names what it found, so a caller who tried to
store a callable gets told which key it was under rather than a serialisation
error thirty frames down.

**At query time.** :func:`check_ordering_is_declared` refuses an ordering that is
not made of :class:`~aqrp.knowledge.enums.SortField` members. Every member is a
field the record carries, so an ordering built from them can never be a relevance
score - and an ordering that arrived as free-form strings could be anything.

**At import time, on demand.** :func:`verify_no_search_surface` walks this
package's own public names - every export, and every public member of every
exported class - and refuses any that claims a forbidden capability. It is what
makes the guarantee testable rather than aspirational: it fails if somebody adds
``rank_by_relevance`` or ``embed_content`` to this package in two years' time. A
guard that has never been observed to fail is not known to be a guard, so
:func:`verify_no_search_surface` accepts an explicit list of names precisely so it
can be shown to fail.

**What is forbidden, and why each one.**

*Embeddings, vector search, semantic similarity, learned relevance.* §21 forbids
all four by name. They share one property that matters more than their
implementation: each turns "what does the base hold about X?" into a judgement
about what X *means*, made by a model nobody recorded, whose answer changes when
the model changes. A retrieval layer that could do it would return a different set
of findings to two researchers asking the same question, and neither would know.

*Ranking and scoring.* §8 requires query ordering to be explicit and
deterministic. An automatic relevance score is an ordering the caller did not
choose, and one that silently decides which of two contradicting claims a reader
sees first - which is §10's prohibition arriving through the back door.

*Deciding a conflict, computing a truth score, weighing evidence.* §10 and §11.
The base holds both claims and all the evidence; the judgement is the research
layer's.

*Automatic tagging and automatic summarisation.* §21. Both write into a record on
the author's behalf, and a tag or a summary nobody wrote is indistinguishable
afterwards from one somebody did.

*Strategy generation, parameter generation, optimisation, model fitting,
autonomous research loops.* §§13, 20 and 21. None of them belongs in a storage
layer, and the architecture contract forbids the imports that would make them
reachable - see the ``knowledge-stores-and-does-not-conclude`` boundary in
``architecture.yaml``.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.knowledge.enums import KnowledgeAssurance, KnowledgeQuality, SortField
from aqrp.knowledge.errors import ForbiddenCapabilityError, QualityLabelError

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "JUDGEMENT_LAYER",
    "check_assurance_is_not_ordered",
    "check_content_is_data",
    "check_ordering_is_declared",
    "check_quality_label",
    "verify_no_search_surface",
]

#: Where a judgement about knowledge belongs, named as a constant so that every
#: refusal can point somewhere rather than merely saying no.
JUDGEMENT_LAYER: Final[str] = "the research layer that produced the evidence"

#: Every capability this module refuses to have, as an operator sees them. The
#: machine-readable form of §§8, 10, 11, 13, 17 and 21 of the module's contract;
#: each entry is quoted back in the error when something asks for one.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "embedding or vector search",
    "semantic similarity between knowledge items",
    "learned or automatic relevance scoring",
    "ranking or scoring retrieval results",
    "deciding which of two contradicting claims is correct",
    "computing a truth, confidence or credibility score",
    "weighing evidence for or against a claim",
    "automatically tagging or classifying knowledge",
    "automatically summarising knowledge",
    "automatically promoting a claim from unverified to verified",
    "generating a hypothesis, conclusion or research plan",
    "generating a trading strategy or parameter set",
    "optimising, searching or selecting a best candidate",
    "training or fitting a model",
    "running an autonomous research loop",
)

#: Name fragments that claim a forbidden capability. Checked against this package's
#: own public surface by :func:`verify_no_search_surface`.
#:
#: Deliberately blunt, and deliberately chosen not to collide with the vocabulary
#: this module legitimately uses. ``summary`` is a field a person writes and is not
#: matched; ``summarise`` and ``auto_summar`` are. ``duplicate_key`` is a grouping
#: key and is not matched; ``merge_duplicates`` would be. A fragment list produces
#: false positives - a function honestly called ``describe_ranking_supplied_by_the_
#: caller`` would trip it - and that is the right trade: the cost of a false
#: positive is renaming a function, and the cost of a false negative is a judgement
#: this layer made that nobody can attribute.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "auto_promote",
    "auto_summar",
    "auto_tag",
    "autotag",
    "bayesian",
    "best_",
    "_best",
    "classify",
    "cluster",
    "confidence",
    "count_evidence",
    "credibility",
    "embed_",
    "embedding",
    "generate_conclusion",
    "generate_hypothesis",
    "generate_parameter",
    "generate_plan",
    "generate_strategy",
    "infer_relation",
    "infer_state",
    "learned_",
    "llm",
    "merge_duplicates",
    "nearest_neighbour",
    "optimise",
    "optimize",
    "pick_best",
    "rank_",
    "_rank",
    "relevance",
    "resolve_conflict",
    "score_",
    "_score",
    "select_best",
    "semantic",
    "similarity",
    "summarise",
    "summarize",
    "train_",
    "trustworthiness",
    "truth_score",
    "vector_search",
    "verdict",
    "weigh_evidence",
)


def check_quality_label(
    *,
    previous: KnowledgeQuality | None,
    proposed: KnowledgeQuality,
    author: str,
) -> KnowledgeQuality:
    """Refuse a validity label that nobody signed.

    §17 of the contract: the knowledge base must never automatically promote an
    item from unverified to verified. Nothing in this package computes a quality
    label - there is no code path that could - so the remaining risk is a caller
    writing one in without saying who asserted it, which would produce a
    ``VERIFIED`` claim that cannot be traced to anybody.

    Args:
        previous: The label the parent version carried, or ``None`` for a first
            statement.
        proposed: The label the new statement claims.
        author: Who is asserting it.

    Returns:
        The proposed label, unchanged. Nothing is coerced, downgraded or defaulted:
        a label this function quietly rewrote would be a label the caller did not
        record.

    Raises:
        QualityLabelError: If ``VERIFIED`` or ``DISPUTED`` is claimed with no
            author. Both are assertions *about* somebody's work, and an
            unattributed one is the single kind of entry an archive cannot act on.

    Example:
        >>> check_quality_label(previous=None, proposed=KnowledgeQuality.VERIFIED, author="rk")
        <KnowledgeQuality.VERIFIED: 'verified'>
        >>> check_quality_label(
        ...     previous=KnowledgeQuality.UNVERIFIED,
        ...     proposed=KnowledgeQuality.VERIFIED,
        ...     author="",
        ... )
        Traceback (most recent call last):
        ...
        aqrp.knowledge.errors.QualityLabelError: a claim cannot become verified...
    """
    if proposed.requires_author and not author.strip():
        message = (
            "a claim cannot become verified or disputed without somebody asserting "
            "it; this module never promotes a label on its own"
        )
        raise QualityLabelError(
            message,
            context={
                "previous": previous.value if previous is not None else "",
                "proposed": proposed.value,
                "judgement_belongs_to": JUDGEMENT_LAYER,
            },
        )
    return proposed


def check_content_is_data(content: Any, *, path: str = "content") -> Any:
    """Refuse knowledge content that is not plain data.

    §18 of the contract: imported text is data, and nothing stored here may be
    executed, imported, evaluated or deserialised into a callable. The canonical
    JSON check every identifier passes through already refuses anything JSON cannot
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
        >>> check_content_is_data({"metric": "sharpe", "value": 0.31, "folds": [1, 2]})
        {'metric': 'sharpe', 'value': 0.31, 'folds': [1, 2]}
        >>> check_content_is_data({"callback": len})
        Traceback (most recent call last):
        ...
        aqrp.knowledge.errors.ForbiddenCapabilityError: knowledge content is data...
    """
    if content is None or isinstance(content, str | int | float | bool):
        return content
    if isinstance(content, dict):
        for key, value in content.items():
            if not isinstance(key, str):
                message = "knowledge content is data; a mapping key must be a string"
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
        "knowledge content is data, never something that could later be called, "
        "imported or evaluated"
    )
    raise ForbiddenCapabilityError(
        message,
        context={
            "path": path,
            "type": type(content).__name__,
            "forbidden": list(FORBIDDEN_CAPABILITIES),
        },
    )


def check_ordering_is_declared(order_by: Sequence[Any]) -> tuple[SortField, ...]:
    """Refuse an ordering that is not made of fields the record carries.

    Args:
        order_by: The ordering a caller supplied.

    Returns:
        The ordering as :class:`~aqrp.knowledge.enums.SortField` members.

    Raises:
        ForbiddenCapabilityError: If any element is not a member. Every member is a
            field a stored version actually carries, so an ordering built from them
            cannot be a relevance score; an ordering that arrived as free-form
            strings could be anything, including one computed from the query.

    Example:
        >>> check_ordering_is_declared([SortField.ITEM_ID])
        (<SortField.ITEM_ID: 'item_id'>,)
        >>> check_ordering_is_declared(["relevance"])
        Traceback (most recent call last):
        ...
        aqrp.knowledge.errors.ForbiddenCapabilityError: a query orders by fields...
    """
    declared: list[SortField] = []
    for name in order_by:
        if isinstance(name, SortField):
            declared.append(name)
            continue
        message = (
            "a query orders by fields the record carries; this module computes no "
            "relevance and has no order of its own to offer"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "supplied": str(name),
                "known": [field.value for field in SortField],
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return tuple(declared)


def verify_no_search_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a name that claims to conclude.

    Walks :mod:`aqrp.knowledge`'s public surface and checks every exported name -
    and every public member of every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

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
        >>> inspected = verify_no_search_surface()
        >>> len(inspected) > 100
        True
        >>> verify_no_search_surface(["rank_by_relevance"])
        Traceback (most recent call last):
        ...
        aqrp.knowledge.errors.ForbiddenCapabilityError: this package exposes a name...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 025 "
                    "does not have; storing knowledge is not judging it"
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
        arrive as ``KnowledgeStore.rank_versions`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is
    # self-inspection - the package reading its own public surface - and not a
    # dependency: a static `import aqrp.knowledge` here would make `guard` depend on
    # the package `__init__` that imports `guard`, which is a real cycle rather than
    # an apparent one.
    package = importlib.import_module("aqrp.knowledge")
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


def check_assurance_is_not_ordered() -> tuple[str, ...]:
    """Refuse this package if a categorical assurance ever became sortable.

    The machine-checkable half of §16. The clause asks for confidence, permits a
    categorical stand-in where the architecture forbids the ordered kind, and this
    architecture does forbid it - so
    :class:`~aqrp.knowledge.enums.KnowledgeAssurance` exists and must stay
    unordered. "Unordered" is easy to promise in a docstring and easy to lose: one
    ``SortField`` member is all it takes for a query to start returning
    ``REPLICATED`` before ``ASSERTED``, at which point the archive has a ranking
    nobody declared and every caller silently inherits it.

    Two things are checked. No :class:`~aqrp.knowledge.enums.SortField` member may
    name the assurance, so no query can order by it. And no assurance member may
    carry a numeric value, so nothing can turn one into a number and sort that
    instead.

    Returns:
        Every assurance member inspected, sorted, so a caller can assert the check
        looked at something rather than passing vacuously.

    Raises:
        ForbiddenCapabilityError: If a sort field names the assurance, or a member
            carries a numeric value.

    Example:
        >>> len(check_assurance_is_not_ordered())
        7
    """
    sortable = sorted(field.value for field in SortField if "assurance" in field.value.lower())
    if sortable:
        message = (
            "a sort field names the assurance label; a categorical label that can be "
            "ordered is a ranking nobody declared"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "sort_fields": sortable,
                "judgement_belongs_to": JUDGEMENT_LAYER,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    # A `StrEnum` value is always a string, so the thing worth checking is not the
    # type but whether somebody wrote a *number into* one - `HIGH = "3"` is an
    # ordering the moment two callers compare it, and it would read as an ordinary
    # member in review.
    numeric = sorted(member.name for member in KnowledgeAssurance if _is_number(member.value))
    if numeric:
        message = "an assurance member's value is a number, which is an ordering"
        raise ForbiddenCapabilityError(
            message,
            context={
                "members": numeric,
                "judgement_belongs_to": JUDGEMENT_LAYER,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return tuple(sorted(member.value for member in KnowledgeAssurance))


def _is_number(value: str) -> bool:
    """Return whether a vocabulary value is a number written as text.

    Args:
        value: The member's value.

    Returns:
        Whether it parses as a number. Used by
        :func:`check_assurance_is_not_ordered`: a categorical label whose members
        are ``"1"``, ``"2"`` and ``"3"`` is an ordered scale wearing a string, and
        the two callers who notice will sort by it.
    """
    try:
        float(value)
    except ValueError:
        return False
    return True
