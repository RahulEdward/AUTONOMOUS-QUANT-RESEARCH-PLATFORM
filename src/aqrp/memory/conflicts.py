"""Two memories that say incompatible things, held as exactly that.

§19 of this module's contract is four lines long and the last one is the whole
design:

    Truth judgement belongs outside Module 026.

So :class:`MemoryConflict` carries both memories, both provenances, both contexts
and the relationship somebody recorded between them - symmetrically, with no
"primary" side and no field a renderer could use to put one above the other. There
is no method that decides which is right, counts evidence on either side, prefers
the more recent, prefers the larger sample or computes a score.

**Detection is enumeration, not inference.** :func:`collect_conflicts` walks the
``CONTRADICTS`` references somebody wrote down and materialises them. It does not
read two pieces of content and decide they disagree, because deciding what two
memories *mean* is exactly the semantic judgement §26 forbids. The cost is stated
plainly in ``docs/MEMORY.md``: two memories that genuinely contradict each other and
that nobody linked are invisible here.

**The resolution status records a decision made elsewhere.** §19 asks for one and
simultaneously forbids this module reaching one, which is not a contradiction: a
*record* of somebody else's judgement is what a memory engine should hold.
:attr:`~aqrp.memory.enums.ConflictState.RESOLVED_ELSEWHERE` is therefore refused
unless the record names who resolved it and what they decided against. Everything
else is structural: ``OPEN`` while both sides are current, ``DORMANT`` once
somebody withdrew one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import ConflictState, ReferenceRole
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import conflict_identity

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.memory.item import MemoryVersion

__all__ = ["MemoryConflict", "collect_conflicts"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryConflict:
    """A recorded disagreement between two memories, held symmetrically.

    Attributes:
        left: One memory.
        right: The other. Which is which carries no meaning: the identity sorts
            them, and both are exposed the same way.
        role: The relationship somebody recorded, normally ``CONTRADICTS``.
        detail: What the person recording the disagreement said it consists of.
            Their note, not this module's finding.
        resolved_by: Who resolved it, outside this module. Required for
            ``RESOLVED_ELSEWHERE``.
        resolution_reference: What they decided against, as an opaque identifier.
            Required for ``RESOLVED_ELSEWHERE``.
        declared_state: A state the caller asserts, or ``None`` to compute the
            structural one. The only value it may take is ``RESOLVED_ELSEWHERE``:
            ``OPEN`` and ``DORMANT`` are facts about the two versions and a caller
            asserting one against the evidence would be recording something untrue.

    Raises:
        MemorySpecError: If the two sides are the same memory, or a resolution is
            claimed without a resolver and a reference, or a structural state is
            asserted.

    Example:
        >>> from aqrp.memory.enums import MemoryStatus, MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.source import MemoryReference
        >>> earlier = MemoryVersion(
        ...     item=MemoryItem(memory_type=MemoryType.SUCCESS, label="feature X helped"),
        ...     status=MemoryStatus.ACTIVE,
        ... )
        >>> later = MemoryVersion(
        ...     item=MemoryItem(memory_type=MemoryType.FAILURE, label="feature X did not help"),
        ...     status=MemoryStatus.ACTIVE,
        ...     references=(
        ...         MemoryReference.to_memory(earlier.version_id, role=ReferenceRole.CONTRADICTS),
        ...     ),
        ... )
        >>> conflict = MemoryConflict(left=later, right=earlier)
        >>> conflict.state
        <ConflictState.OPEN: 'open'>
        >>> conflict.conflict_id.startswith("mc-")
        True
    """

    left: MemoryVersion
    right: MemoryVersion
    role: ReferenceRole = ReferenceRole.CONTRADICTS
    detail: str = ""
    resolved_by: str = ""
    resolution_reference: str = ""
    declared_state: ConflictState | None = None

    def __post_init__(self) -> None:
        """Refuse a conflict that could not stand, or a resolution nobody made.

        Raises:
            MemorySpecError: If both sides are the same recording; if
                ``RESOLVED_ELSEWHERE`` is declared without a resolver and a
                reference; or if ``OPEN`` or ``DORMANT`` is declared, which are
                structural facts this record computes and a caller may not assert.
        """
        if self.left.version_id == self.right.version_id:
            message = "a memory does not conflict with itself"
            raise MemorySpecError(message, context={"version_id": self.left.version_id})
        if self.declared_state is None:
            return
        if self.declared_state is not ConflictState.RESOLVED_ELSEWHERE:
            message = (
                "open and dormant are facts about the two memories, computed here; "
                "only a resolution reached elsewhere can be declared"
            )
            raise MemorySpecError(message, context={"declared": self.declared_state.value})
        if not (self.resolved_by.strip() and self.resolution_reference.strip()):
            message = (
                "a resolved conflict names who resolved it and what they decided "
                "against; this module never resolves one"
            )
            raise MemorySpecError(
                message,
                context={
                    "resolved_by": self.resolved_by,
                    "resolution_reference": self.resolution_reference,
                },
            )

    @property
    def state(self) -> ConflictState:
        """Return where the disagreement stands.

        Returns:
            ``RESOLVED_ELSEWHERE`` when a resolution was recorded, otherwise
            ``OPEN`` while both sides are current and ``DORMANT`` once either has
            been withdrawn, superseded, expired, consolidated or archived. The
            first is a record of somebody's judgement; the other two are facts
            about the two versions and nothing else.

        Example:
            >>> from aqrp.memory.enums import MemoryStatus, MemoryType
            >>> from aqrp.memory.item import MemoryItem, MemoryVersion
            >>> alive = MemoryVersion(
            ...     item=MemoryItem(memory_type=MemoryType.SUCCESS, label="a"),
            ...     status=MemoryStatus.ACTIVE,
            ... )
            >>> gone = MemoryVersion(
            ...     item=MemoryItem(memory_type=MemoryType.FAILURE, label="b"),
            ...     status=MemoryStatus.RETRACTED,
            ... )
            >>> MemoryConflict(left=alive, right=gone).state
            <ConflictState.DORMANT: 'dormant'>
        """
        if self.declared_state is not None:
            return self.declared_state
        if self.left.status.is_current and self.right.status.is_current:
            return ConflictState.OPEN
        return ConflictState.DORMANT

    @property
    def conflict_id(self) -> str:
        """Return the identifier of this disagreement.

        Returns:
            The identifier under the ``mc-`` prefix, over the **sorted** pair, so
            one disagreement recorded from both sides is one conflict.
        """
        return conflict_identity(
            role=self.role.value, version_ids=[self.left.version_id, self.right.version_id]
        )

    @property
    def version_ids(self) -> tuple[str, str]:
        """Return the two recordings, sorted.

        Returns:
            The pair in sorted order, which is the order the identity uses and the
            only order this record offers - there is no "first" side.
        """
        pair = sorted((self.left.version_id, self.right.version_id))
        return (pair[0], pair[1])

    def describe(self) -> dict[str, Any]:
        """Return the disagreement as a JSON-ready mapping.

        Returns:
            Both sides in full and symmetrically: label, content fingerprint,
            provenance fingerprint, status and grounding for each. A renderer
            reading this has no field that would let it put one above the other,
            which is deliberate.
        """
        return {
            "conflict_id": self.conflict_id,
            "role": self.role.value,
            "state": self.state.value,
            "detail": self.detail,
            "resolved_by": self.resolved_by,
            "resolution_reference": self.resolution_reference,
            "sides": [_side(self.left), _side(self.right)],
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.left.item.label} <-> {self.right.item.label} ({self.state.value})"


def _side(version: MemoryVersion) -> dict[str, Any]:
    """Return one side of a conflict, rendered the same way as the other.

    Args:
        version: The recording.

    Returns:
        The fields a reader needs to weigh it themselves.
    """
    return {
        "version_id": version.version_id,
        "label": version.item.label,
        "memory_type": version.memory_type.value,
        "grounding": version.grounding.value,
        "status": version.status.value,
        "scope_path": version.scope.path,
        "content_fingerprint": version.content_fingerprint,
        "provenance_fingerprint": version.provenance_fingerprint,
        "stated_confidence": version.stated_confidence,
    }


def collect_conflicts(versions: Iterable[MemoryVersion]) -> tuple[MemoryConflict, ...]:
    """Return every disagreement somebody recorded among a set of memories.

    Walks the ``CONTRADICTS`` references the recordings carry and materialises each
    into a :class:`MemoryConflict` holding both sides in full. A reference whose
    target is not in the supplied set is skipped rather than reported, because a
    conflict record needs both sides and half of one would be a claim about a memory
    that is not there.

    Args:
        versions: The recordings to walk.

    Returns:
        The conflicts, sorted by identifier and de-duplicated - a disagreement
        recorded from both sides is one conflict, because the identity sorts its
        endpoints.

    Example:
        >>> from aqrp.memory.enums import MemoryStatus, MemoryType
        >>> from aqrp.memory.item import MemoryItem, MemoryVersion
        >>> from aqrp.memory.source import MemoryReference
        >>> first = MemoryVersion(
        ...     item=MemoryItem(memory_type=MemoryType.SUCCESS, label="helped"),
        ...     status=MemoryStatus.ACTIVE,
        ... )
        >>> second = MemoryVersion(
        ...     item=MemoryItem(memory_type=MemoryType.FAILURE, label="did not help"),
        ...     status=MemoryStatus.ACTIVE,
        ...     references=(
        ...         MemoryReference.to_memory(first.version_id, role=ReferenceRole.CONTRADICTS),
        ...     ),
        ... )
        >>> found = collect_conflicts([first, second])
        >>> len(found), found[0].state.value
        (1, 'open')

        Two memories that disagree in their words and that nobody linked are not
        found, and that is the intended behaviour rather than a gap:

        >>> unlinked = MemoryVersion(
        ...     item=MemoryItem(memory_type=MemoryType.FAILURE, label="also did not help"),
        ...     status=MemoryStatus.ACTIVE,
        ... )
        >>> len(collect_conflicts([first, unlinked]))
        0
    """
    held = {version.version_id: version for version in versions}
    found: dict[str, MemoryConflict] = {}
    for version in held.values():
        for reference in version.references:
            if reference.role is not ReferenceRole.CONTRADICTS:
                continue
            other = held.get(reference.target_id)
            if other is None:
                continue
            conflict = MemoryConflict(
                left=version, right=other, role=reference.role, detail=reference.detail
            )
            found.setdefault(conflict.conflict_id, conflict)
    return tuple(found[key] for key in sorted(found))
