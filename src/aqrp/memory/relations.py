"""Relationships between memories, and the four things rev. §13 refuses to accept.

A memory on its own says what happened. A memory that names what it was derived
from, what caused it, what it reproduces and what it contradicts says how the
programme got there, and that second thing is what a reader two years later
actually needs.

:class:`MemoryLink` is one such edge: a source recording, a target, a
:class:`~aqrp.memory.enums.ReferenceRole` saying what the edge asserts, and a
content-derived identity. Symmetric roles sort their endpoints into that identity,
so one disagreement written down by both parties is one edge rather than two.

**Four things are refused, and none of them is repaired.**

* *Invalid endpoints.* A blank source or target, or a target under a role that
  cannot point at that kind of thing.
* *Forbidden self-relations.* A memory cannot be derived from itself, supersede
  itself, correct itself, cause itself, reproduce itself or resolve itself. Under
  the remaining roles a self-loop is merely useless, and useless is the caller's
  business.
* *Duplicate conflicting edges.* The same pair recorded as both contradicting and
  bearing out, or as each superseding the other. Both cannot hold, and a store
  that accepted both would answer "does this contradict that?" with "yes and no".
* *Cycles under an acyclic role.* Derivation, supersession, correction, causation,
  reproduction and resolution all run one way; a loop in any of them is a mistake
  somebody made rather than a fact about the research.

rev. §13 says **never silently repair a relationship**, and this module does not.
Every
check raises :class:`~aqrp.memory.errors.MemoryRelationError` naming the edges
involved, and the caller decides which one was wrong. The alternative - dropping
the newest edge, or breaking the cycle at whichever node the traversal reached
first - produces a graph that describes something nobody recorded and describes it
convincingly enough that nobody checks.

**Nothing here infers an edge.** There is no function that reads two memories and
returns whether they contradict each other, and there could not be one: deciding
that is deciding what two memories mean, which rev. §3 forbids this layer doing.
:func:`collect_link_conflicts` enumerates the conflicts *among links somebody
recorded* and looks for nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import ReferenceKind, ReferenceRole
from aqrp.memory.errors import MemoryRelationError
from aqrp.memory.identity import link_identity
from aqrp.memory.serialization import sorted_mapping

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "INCOMPATIBLE_ROLE_PAIRS",
    "MemoryLink",
    "check_links_acyclic",
    "check_no_conflicting_links",
    "collect_link_conflicts",
]

#: Roles that cannot both hold between the same ordered pair of endpoints, as
#: unordered pairs of role values.
#:
#: Two entries, and both are genuine contradictions rather than stylistic
#: objections. A pair recorded as both ``CONTRADICTS`` and ``SUPPORTS`` says the
#: later memory both does and does not bear out the earlier one. A pair recorded as
#: ``SUPERSEDES`` in both directions says each replaced the other, which leaves no
#: answer to "which one is current?".
#:
#: Deliberately short. A longer list would start encoding judgements about which
#: combinations are *unlikely* rather than which are *impossible*, and an unlikely
#: combination is exactly the kind of thing a research record exists to preserve.
INCOMPATIBLE_ROLE_PAIRS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({ReferenceRole.CONTRADICTS.value, ReferenceRole.SUPPORTS.value}),
        frozenset({ReferenceRole.SUPERSEDES.value}),
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryLink:
    """One recorded relationship, from a memory version to something else.

    Attributes:
        source_id: The recording the link is held by, as an opaque string.
            Required.
        target_id: What it points at, as an opaque string. Required, and never
            dereferenced: a target may be a memory, a knowledge item, an
            experiment, a run or an artifact, and this module resolves none of
            them.
        role: What the link asserts.
        target_kind: What sort of thing the target is. Defaults to
            :attr:`~aqrp.memory.enums.ReferenceKind.MEMORY`.
        note: What the author wrote about the link, if anything.
        recorded_by: Who recorded it, where the caller named somebody.

    Raises:
        MemoryRelationError: If either endpoint is blank, or the link points at
            itself under a role that forbids it.

    Example:
        >>> link = MemoryLink(
        ...     source_id="mv-b",
        ...     target_id="mv-a",
        ...     role=ReferenceRole.DERIVED_FROM,
        ... )
        >>> link.link_id.startswith("mn-")
        True
        >>> link.is_acyclic
        True
        >>> MemoryLink(source_id="mv-a", target_id="mv-a", role=ReferenceRole.SUPERSEDES)
        Traceback (most recent call last):
            ...
        aqrp.memory.errors.MemoryRelationError: a memory link under 'supersedes' ...
    """

    source_id: str
    target_id: str
    role: ReferenceRole
    target_kind: ReferenceKind = ReferenceKind.MEMORY
    note: str = ""
    recorded_by: str = ""

    def __post_init__(self) -> None:
        """Refuse a blank endpoint and a forbidden self-relation.

        Raises:
            MemoryRelationError: If ``source_id`` or ``target_id`` is blank, or the
                two are equal under a role that runs one way. A memory derived from
                itself is not a memory with an unusual provenance; it is a
                provenance chain that never terminates.
        """
        for name in ("source_id", "target_id"):
            value = getattr(self, name)
            if not str(value).strip():
                readable = name.replace("_", " ")
                message = f"a memory link needs a {readable}"
                raise MemoryRelationError(message, context={"role": self.role.value, name: value})
            object.__setattr__(self, name, str(value).strip())
        if self.source_id == self.target_id and self.role.is_acyclic:
            message = f"a memory link under {self.role.value!r} cannot point at itself"
            raise MemoryRelationError(
                message, context={"endpoint": self.source_id, "role": self.role.value}
            )
        object.__setattr__(self, "note", self.note.strip())

    @property
    def link_id(self) -> str:
        """Return this link's content-derived identifier.

        Returns:
            The identifier under the ``mn-`` prefix. Symmetric roles sort their
            endpoints into it, so the same relationship recorded from both sides
            is one edge; directional roles keep their order, because reversing one
            reverses the claim.
        """
        return link_identity(
            source_id=self.source_id,
            target_id=self.target_id,
            role=self.role.value,
            target_kind=self.target_kind.value,
            symmetric=self.role.is_symmetric,
        )

    @property
    def is_acyclic(self) -> bool:
        """Return whether a cycle through this link would be a contradiction.

        Returns:
            :attr:`~aqrp.memory.enums.ReferenceRole.is_acyclic` for this link's
            role. Read straight off the vocabulary rather than decided here, so
            there is one place that says which relations run one way.
        """
        return self.role.is_acyclic

    @property
    def endpoints(self) -> tuple[str, str]:
        """Return the two endpoints in the order identity uses.

        Returns:
            The pair, sorted for a symmetric role and left in source-then-target
            order otherwise.
        """
        if self.role.is_symmetric:
            first, second = sorted((self.source_id, self.target_id))
            return (first, second)
        return (self.source_id, self.target_id)

    def to_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document or snapshot stores.

        Returns:
            The link's fields plus its identifier, keys sorted.
        """
        return sorted_mapping(
            {
                "link_id": self.link_id,
                "source_id": self.source_id,
                "target_id": self.target_id,
                "role": self.role.value,
                "target_kind": self.target_kind.value,
                "note": self.note,
                "recorded_by": self.recorded_by,
            }
        )


def collect_link_conflicts(links: Iterable[MemoryLink]) -> tuple[tuple[str, str], ...]:
    """Return the pairs of recorded links whose roles cannot both hold.

    Args:
        links: The links to examine.

    Returns:
        Each conflicting pair as its two ``mn-`` identifiers, the pair sorted and
        the sequence sorted, so the same input always reports the same conflicts in
        the same order. Empty when there are none.

        **This enumerates; it does not resolve.** Which of two incompatible links
        is wrong is a question about the research, and rev. §13 leaves it with
        recorded them.

    Example:
        >>> agrees = MemoryLink(source_id="mv-b", target_id="mv-a", role=ReferenceRole.SUPPORTS)
        >>> disagrees = MemoryLink(
        ...     source_id="mv-b", target_id="mv-a", role=ReferenceRole.CONTRADICTS
        ... )
        >>> len(collect_link_conflicts([agrees, disagrees]))
        1
    """
    by_pair: dict[tuple[str, str], list[MemoryLink]] = {}
    for link in links:
        by_pair.setdefault(tuple(sorted(link.endpoints)), []).append(link)  # type: ignore[arg-type]

    found: set[tuple[str, str]] = set()
    for group in by_pair.values():
        for index, left in enumerate(group):
            for right in group[index + 1 :]:
                if not _roles_conflict(left, right):
                    continue
                pair = tuple(sorted((left.link_id, right.link_id)))
                found.add(pair)  # type: ignore[arg-type]
    return tuple(sorted(found))


def _roles_conflict(left: MemoryLink, right: MemoryLink) -> bool:
    """Return whether two links between the same pair cannot both hold.

    Args:
        left: One link.
        right: The other.

    Returns:
        Whether the roles are an incompatible combination. A role paired with
        itself conflicts only when it is directional and the two run opposite ways -
        two people recording the same derivation is agreement, whereas each of two
        memories superseding the other is not.
    """
    roles = frozenset({left.role.value, right.role.value})
    if roles not in INCOMPATIBLE_ROLE_PAIRS:
        return False
    if len(roles) == 1:
        return left.endpoints != right.endpoints
    return True


def check_no_conflicting_links(links: Iterable[MemoryLink]) -> None:
    """Raise if any two recorded links between the same pair cannot both hold.

    Args:
        links: The links to check.

    Raises:
        MemoryRelationError: If a conflicting pair is present, naming every pair
            found. Nothing is dropped and nothing is preferred: rev. §13 forbids the
            silent repair, and choosing between two records of what happened is
            not a choice this layer is entitled to make.

    Example:
        >>> check_no_conflicting_links(
        ...     [MemoryLink(source_id="mv-b", target_id="mv-a", role=ReferenceRole.SUPPORTS)]
        ... )
    """
    conflicts = collect_link_conflicts(links)
    if conflicts:
        message = "memory links between the same endpoints assert incompatible roles"
        raise MemoryRelationError(message, context={"pairs": [list(pair) for pair in conflicts]})


def check_links_acyclic(links: Iterable[MemoryLink]) -> None:
    """Raise if the links close a cycle under a role that runs one way.

    Args:
        links: The links to check. Roles for which
            :attr:`~aqrp.memory.enums.ReferenceRole.is_acyclic` is false are
            ignored - a symmetric role makes a cycle of every recorded pair, and
            refusing those would refuse the vocabulary.

    Raises:
        MemoryRelationError: If any acyclic role contains a cycle, naming the role
            and the endpoints on the cycle in the order they were reached. The
            cycle is **not** broken: which edge is wrong is a question about what
            actually happened, and a traversal order is not an answer to it.

    Example:
        >>> ok = [
        ...     MemoryLink(source_id="mv-b", target_id="mv-a", role=ReferenceRole.DERIVED_FROM),
        ...     MemoryLink(source_id="mv-c", target_id="mv-b", role=ReferenceRole.DERIVED_FROM),
        ... ]
        >>> check_links_acyclic(ok)
        >>> loop = [
        ...     *ok,
        ...     MemoryLink(source_id="mv-a", target_id="mv-c", role=ReferenceRole.DERIVED_FROM),
        ... ]
        >>> check_links_acyclic(loop)
        Traceback (most recent call last):
            ...
        aqrp.memory.errors.MemoryRelationError: memory links close a cycle ...
    """
    edges: dict[str, dict[str, list[str]]] = {}
    for link in links:
        if not link.is_acyclic:
            continue
        edges.setdefault(link.role.value, {}).setdefault(link.source_id, []).append(link.target_id)

    for role in sorted(edges):
        cycle = _find_cycle(edges[role])
        if cycle is not None:
            message = "memory links close a cycle under a role that runs one way"
            raise MemoryRelationError(message, context={"role": role, "cycle": list(cycle)})


def _find_cycle(adjacency: Mapping[str, Sequence[str]]) -> tuple[str, ...] | None:
    """Return one cycle in a directed graph, or ``None``.

    Args:
        adjacency: Nodes to the nodes they point at.

    Returns:
        The nodes on a cycle, first repeated at the end, or ``None`` when the graph
        is acyclic. Nodes and successors are walked in sorted order so the same
        graph always reports the same cycle - a diagnostic that varied between runs
        would send two people looking at two different edges.
    """
    colour: dict[str, int] = {}
    stack: list[str] = []

    def walk(node: str) -> tuple[str, ...] | None:
        colour[node] = 1
        stack.append(node)
        for successor in sorted(adjacency.get(node, ())):
            state = colour.get(successor, 0)
            if state == 1:
                start = stack.index(successor)
                return (*stack[start:], successor)
            if state == 0:
                found = walk(successor)
                if found is not None:
                    return found
        colour[node] = 2
        stack.pop()
        return None

    for node in sorted(adjacency):
        if colour.get(node, 0) == 0:
            found = walk(node)
            if found is not None:
                return found
    return None
