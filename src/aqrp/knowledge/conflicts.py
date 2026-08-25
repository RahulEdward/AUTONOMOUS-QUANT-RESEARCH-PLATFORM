"""Knowledge that disagrees, kept as a disagreement.

Two findings can say opposite things about the same feature, and both can be
honestly recorded, well provenanced and supported by real evidence:

.. code-block:: text

    A: "Feature X improved out-of-sample performance."   run 2024-03, 800 bars
    B: "Feature X did not improve performance."          run 2025-11, 40,000 bars

§10 of this module's contract is unambiguous about what happens next: **nothing**.
The knowledge base does not decide which is correct, does not compute a truth
score, does not weigh the evidence on either side, does not prefer the more recent
claim, does not prefer the larger sample and does not prefer the profitable
conclusion. It stores both claims, both provenances, both bodies of evidence and
the context of each, and it makes the disagreement *visible* so that a researcher
looking at the feature sees it rather than reading whichever of the two the query
happened to return.

:func:`detect_conflicts` is that visibility. It reads ``contradicts`` edges out of
the relation graph and materialises each as a :class:`KnowledgeConflict` carrying
both sides in full. It **detects** rather than accumulates - the roadmap criterion
for this module - and detection here means enumeration, not inference: an edge
somebody recorded becomes a conflict record, and two items that merely disagree in
their prose without anybody having said so do not. Inferring a contradiction from
text would require deciding what two sentences mean, which is exactly the semantic
judgement §21 forbids.

**The state is structural, not editorial.** A conflict is ``OPEN`` when both sides
are ``ACTIVE`` and ``DORMANT`` when at least one side has been retracted,
superseded or archived. There is no ``RESOLVED``: a conflict stops standing here
only because somebody withdrew a claim, which is an act that is itself recorded,
attributed and reversible - and not because this module concluded anything.

**Nothing is counted.** There is deliberately no method that returns how many
pieces of evidence support each side, because a caller given two numbers will
compare them, and a comparison of evidence counts is a verdict computed by
arithmetic nobody chose. The evidence is on the record, in full, on both sides.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.enums import ConflictState, RelationKind
from aqrp.knowledge.identity import KNOWLEDGE_ENGINE_VERSION
from aqrp.knowledge.serialization import stamp
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from aqrp.knowledge.item import KnowledgeVersion
    from aqrp.knowledge.relations import KnowledgeRelation, KnowledgeRelationGraph

__all__ = ["KnowledgeConflict", "detect_conflicts"]


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeConflict:
    """One recorded disagreement, with both sides intact.

    Attributes:
        relation: The ``contradicts`` edge somebody recorded. The conflict exists
            because of this edge and for no other reason.
        left: One of the two statements, in full.
        right: The other, in full.
        state: Whether both sides are still live.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeStatus, KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> from aqrp.knowledge.relations import KnowledgeRelation
        >>> better = KnowledgeVersion(
        ...     item=KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="X helps"),
        ...     content={"improved": True},
        ...     status=KnowledgeStatus.ACTIVE,
        ... )
        >>> worse = KnowledgeVersion(
        ...     item=KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="X does not help"),
        ...     content={"improved": False},
        ...     status=KnowledgeStatus.ACTIVE,
        ... )
        >>> edge = KnowledgeRelation(
        ...     kind=RelationKind.CONTRADICTS,
        ...     source_id=better.version_id,
        ...     target_id=worse.version_id,
        ... )
        >>> conflict = KnowledgeConflict(relation=edge, left=better, right=worse)
        >>> conflict.state
        <ConflictState.OPEN: 'open'>
        >>> sorted(conflict.version_ids) == sorted([better.version_id, worse.version_id])
        True
    """

    relation: KnowledgeRelation
    left: KnowledgeVersion
    right: KnowledgeVersion
    state: ConflictState = ConflictState.OPEN

    @property
    def conflict_id(self) -> str:
        """Return this disagreement's deterministic identifier.

        Returns:
            A digest over the edge identifier and the engine version. Because the
            ``contradicts`` edge is symmetric, recording the disagreement from
            either side produces the same conflict identifier.
        """
        return hash_value(
            {"engine": KNOWLEDGE_ENGINE_VERSION, "relation": self.relation.relation_id}
        )

    @property
    def version_ids(self) -> tuple[str, str]:
        """Return the two statements' identifiers.

        Returns:
            The pair, in the order the edge's identity uses.
        """
        return (self.left.version_id, self.right.version_id)

    def describe(self) -> dict[str, Any]:
        """Return the conflict as a JSON-ready mapping.

        Returns:
            Both statements in full, the edge, and the state. Deliberately
            symmetric: there is no "primary" side, no "challenger", and no field
            that would let a renderer put one above the other by default.
        """
        return stamp(
            {
                "conflict_id": self.conflict_id,
                "state": self.state.value,
                "relation": self.relation.describe(),
                "left": self.left.describe(),
                "right": self.right.describe(),
            }
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.state.value}: {self.left.item.label} <> {self.right.item.label}"


def detect_conflicts(
    versions: Iterable[KnowledgeVersion],
    graph: KnowledgeRelationGraph,
) -> tuple[KnowledgeConflict, ...]:
    """Return every recorded contradiction, with both sides resolved.

    Args:
        versions: The statements to resolve edge endpoints against. Anything the
            edges name that is not here is skipped rather than fabricated: a
            conflict record with one side missing would show a disagreement
            without showing what it is with.
        graph: The relation graph holding the ``contradicts`` edges.

    Returns:
        The conflicts, in conflict-identifier order. Deterministic and total:
        two processes given the same versions and the same graph return the same
        list in the same order.

        **Only edges somebody recorded become conflicts.** Nothing here compares
        two pieces of content to decide whether they disagree - that would mean
        deciding what they mean, and §21 forbids the semantic machinery it would
        take. A contradiction the archive holds is a contradiction a researcher
        wrote down.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeStatus, KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> from aqrp.knowledge.relations import KnowledgeRelation, KnowledgeRelationGraph
        >>> yes = KnowledgeVersion(
        ...     item=KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="X helps"),
        ...     content={"improved": True},
        ...     status=KnowledgeStatus.ACTIVE,
        ... )
        >>> no = KnowledgeVersion(
        ...     item=KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="X does not help"),
        ...     content={"improved": False},
        ...     status=KnowledgeStatus.RETRACTED,
        ... )
        >>> graph = KnowledgeRelationGraph(
        ...     [
        ...         KnowledgeRelation(
        ...             kind=RelationKind.CONTRADICTS,
        ...             source_id=yes.version_id,
        ...             target_id=no.version_id,
        ...         )
        ...     ]
        ... )
        >>> found = detect_conflicts([yes, no], graph)
        >>> len(found)
        1
        >>> found[0].state
        <ConflictState.DORMANT: 'dormant'>
    """
    known: Mapping[str, KnowledgeVersion] = {version.version_id: version for version in versions}
    conflicts: list[KnowledgeConflict] = []
    for relation in graph.relations(kind=RelationKind.CONTRADICTS):
        left = known.get(relation.source_id)
        right = known.get(relation.target_id)
        if left is None or right is None:
            continue
        both_live = left.status.is_current and right.status.is_current
        conflicts.append(
            KnowledgeConflict(
                relation=relation,
                left=left,
                right=right,
                state=ConflictState.OPEN if both_live else ConflictState.DORMANT,
            )
        )
    return tuple(sorted(conflicts, key=lambda conflict: conflict.conflict_id))
