"""Narrowing a query before it is evaluated, without changing what it returns.

:class:`KnowledgeIndex` is nine inverted maps - type, status, quality, origin,
tag, category, author, source, and the four provenance registers - from a value to
the set of version identifiers carrying it. A store consults it to reduce the set
of versions a filter has to be evaluated against.

**The index is an optimisation and nothing else.** This is the property the whole
design turns on: a query answered with the index and the same query answered by
scanning every version must return the same versions in the same order. The index
therefore does exactly one thing - it produces a *candidate set that is a superset
of the answer* - and the filter is then evaluated in full against every candidate.
:meth:`KnowledgeIndex.candidates` returns ``None`` when it cannot narrow, and the
store falls back to a scan; it never returns a set it has decided is the answer,
because an index that could decide would be an index that could be wrong.

**Nothing here ranks.** There is no posting-list scoring, no term frequency, no
inverse document frequency and no notion of how well a candidate matched. Those are
the machinery of a relevance engine, §8 and §21 forbid one, and the absence is
structural rather than a matter of restraint: the index maps values to sets, and a
set has no order to be a ranking.

**The index is rebuilt, never patched.** :meth:`KnowledgeIndex.build` takes the
versions and returns a new index. A store that mutated an index in place would
have two representations of one truth and no way to tell when they diverged; here
the index has a fingerprint, the fingerprint is over the version identifiers it was
built from, and a stale index is therefore detectable rather than merely unlikely.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from aqrp.knowledge.serialization import sorted_tuple
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.knowledge.item import KnowledgeVersion
    from aqrp.knowledge.query import KnowledgeFilter

__all__ = ["KnowledgeIndex"]


class KnowledgeIndex:
    """Inverted maps from a stored value to the versions carrying it.

    Example:
        >>> from aqrp.knowledge.enums import KnowledgeType
        >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
        >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="no edge")
        >>> stated = KnowledgeVersion(item=item, content={"edge": False}, tags=("negative",))
        >>> index = KnowledgeIndex.build([stated])
        >>> index.size
        1
        >>> index.by_tag("negative") == (stated.version_id,)
        True
        >>> index.by_tag("absent")
        ()
    """

    __slots__ = (
        "_by_artifact",
        "_by_author",
        "_by_category",
        "_by_dataset",
        "_by_experiment",
        "_by_model",
        "_by_origin",
        "_by_quality",
        "_by_run",
        "_by_source",
        "_by_status",
        "_by_tag",
        "_by_type",
        "_version_ids",
    )

    def __init__(self) -> None:
        """Build an empty index. Use :meth:`build` to populate one."""
        self._by_type: dict[str, set[str]] = defaultdict(set)
        self._by_status: dict[str, set[str]] = defaultdict(set)
        self._by_quality: dict[str, set[str]] = defaultdict(set)
        self._by_origin: dict[str, set[str]] = defaultdict(set)
        self._by_tag: dict[str, set[str]] = defaultdict(set)
        self._by_category: dict[str, set[str]] = defaultdict(set)
        self._by_author: dict[str, set[str]] = defaultdict(set)
        self._by_source: dict[str, set[str]] = defaultdict(set)
        self._by_artifact: dict[str, set[str]] = defaultdict(set)
        self._by_dataset: dict[str, set[str]] = defaultdict(set)
        self._by_experiment: dict[str, set[str]] = defaultdict(set)
        self._by_run: dict[str, set[str]] = defaultdict(set)
        self._by_model: dict[str, set[str]] = defaultdict(set)
        self._version_ids: set[str] = set()

    @classmethod
    def build(cls, versions: Iterable[KnowledgeVersion]) -> KnowledgeIndex:
        """Return a fresh index over a set of versions.

        Args:
            versions: The statements to index.

        Returns:
            The index. Built from scratch rather than patched, so it cannot drift
            from the store it describes.
        """
        index = cls()
        for version in versions:
            index._add(version)
        return index

    def _add(self, version: KnowledgeVersion) -> None:
        """Record one version in every map that applies to it.

        Args:
            version: The statement to index.
        """
        version_id = version.version_id
        self._version_ids.add(version_id)
        self._by_type[version.item.knowledge_type.value].add(version_id)
        self._by_status[version.status.value].add(version_id)
        self._by_quality[version.quality.value].add(version_id)
        self._by_origin[version.provenance.origin.value].add(version_id)
        for tag in version.tags:
            self._by_tag[tag].add(version_id)
        for category in version.item.categories:
            self._by_category[category].add(version_id)
        if version.author:
            self._by_author[version.author].add(version_id)
        for source_id in version.provenance.source_ids:
            self._by_source[source_id].add(version_id)
        for artifact_id in version.provenance.artifact_ids:
            self._by_artifact[artifact_id].add(version_id)
        self._record_registers(version, version_id)

    def _record_registers(self, version: KnowledgeVersion, version_id: str) -> None:
        """Record the four single-valued provenance registers.

        Args:
            version: The statement.
            version_id: Its identifier.
        """
        provenance = version.provenance
        for table, value in (
            (self._by_dataset, provenance.dataset_id),
            (self._by_experiment, provenance.experiment_id),
            (self._by_run, provenance.run_id),
            (self._by_model, provenance.model_id),
        ):
            if value:
                table[value].add(version_id)

    @property
    def size(self) -> int:
        """Return how many versions the index covers."""
        return len(self._version_ids)

    @property
    def version_ids(self) -> tuple[str, ...]:
        """Return every indexed identifier, sorted."""
        return sorted_tuple(self._version_ids)

    def by_tag(self, tag: str) -> tuple[str, ...]:
        """Return the versions carrying one tag, sorted.

        Args:
            tag: The tag.

        Returns:
            The identifiers, or an empty tuple.
        """
        return sorted_tuple(self._by_tag.get(tag, set()))

    def by_type(self, knowledge_type: str) -> tuple[str, ...]:
        """Return the versions of one kind, sorted.

        Args:
            knowledge_type: The member value.

        Returns:
            The identifiers, or an empty tuple.
        """
        return sorted_tuple(self._by_type.get(knowledge_type, set()))

    def by_status(self, status: str) -> tuple[str, ...]:
        """Return the versions in one status, sorted.

        Args:
            status: The member value.

        Returns:
            The identifiers, or an empty tuple.
        """
        return sorted_tuple(self._by_status.get(status, set()))

    def by_source(self, source_id: str) -> tuple[str, ...]:
        """Return the versions whose provenance names one source, sorted.

        Args:
            source_id: The ``ks-`` identifier.

        Returns:
            The identifiers, or an empty tuple.
        """
        return sorted_tuple(self._by_source.get(source_id, set()))

    def candidates(self, selector: KnowledgeFilter) -> set[str] | None:
        """Return a superset of the versions a filter can match, or ``None``.

        The one method a store calls. It intersects the postings of whichever
        constraints the index can answer and returns the result; a caller then
        evaluates the *whole* filter against each candidate.

        Args:
            selector: The filter being answered.

        Returns:
            A set that is guaranteed to contain every match, or ``None`` when the
            index cannot narrow - in which case the store scans everything.

            **A superset, never the answer.** Constraints the index does not model
            (the date window, the text comparison, ``tags_all``, the relation
            criterion) are not applied here at all, which is why the result can only
            be too large and never too small. An index that returned the answer
            would be a second implementation of matching, and the two would
            eventually disagree about a record nobody was looking at.

        Example:
            >>> from aqrp.knowledge.enums import KnowledgeType
            >>> from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
            >>> from aqrp.knowledge.query import KnowledgeFilter
            >>> item = KnowledgeItem(knowledge_type=KnowledgeType.RESULT, label="no edge")
            >>> stated = KnowledgeVersion(item=item, content={}, tags=("negative",))
            >>> index = KnowledgeIndex.build([stated])
            >>> index.candidates(KnowledgeFilter()) is None
            True
            >>> index.candidates(KnowledgeFilter(tags_any=("negative",))) == {stated.version_id}
            True
        """
        postings: list[set[str]] = []
        self._collect_vocabulary_postings(selector, postings)
        self._collect_reference_postings(selector, postings)
        if not postings:
            return None
        narrowed = postings[0]
        for posting in postings[1:]:
            narrowed = narrowed & posting
        return narrowed

    def _collect_vocabulary_postings(
        self, selector: KnowledgeFilter, postings: list[set[str]]
    ) -> None:
        """Add postings for the closed-vocabulary constraints.

        Args:
            selector: The filter.
            postings: Accumulator.
        """
        for table, values in (
            (self._by_type, [value.value for value in selector.knowledge_types]),
            (self._by_status, [value.value for value in selector.statuses]),
            (self._by_quality, [value.value for value in selector.qualities]),
            (self._by_origin, [value.value for value in selector.origins]),
            (self._by_tag, list(selector.tags_any)),
            (self._by_category, list(selector.categories)),
            (self._by_author, list(selector.authors)),
        ):
            if values:
                postings.append(_union(table, values))

    def _collect_reference_postings(
        self, selector: KnowledgeFilter, postings: list[set[str]]
    ) -> None:
        """Add postings for the identifier constraints.

        Args:
            selector: The filter.
            postings: Accumulator.
        """
        if selector.version_ids:
            postings.append(set(selector.version_ids) & self._version_ids)
        for table, values in (
            (self._by_source, list(selector.source_ids)),
            (self._by_artifact, list(selector.artifact_ids)),
            (self._by_dataset, list(selector.dataset_ids)),
            (self._by_experiment, list(selector.experiment_ids)),
            (self._by_run, list(selector.run_ids)),
            (self._by_model, list(selector.model_ids)),
        ):
            if values:
                postings.append(_union(table, values))

    def fingerprint(self) -> str:
        """Return a digest over what the index was built from.

        Returns:
            The digest of the sorted version identifiers. A store compares it
            against the digest of what it now holds, so a stale index is detected
            rather than trusted.
        """
        return hash_value(list(self.version_ids))


def _union(table: dict[str, set[str]], values: Iterable[str]) -> set[str]:
    """Return the union of the postings for several values.

    Args:
        table: One inverted map.
        values: The values whose postings to combine.

    Returns:
        The union, empty when none of the values is present. An empty union is
        correct rather than a signal to give up: a filter naming a tag nothing
        carries matches nothing.
    """
    found: set[str] = set()
    for value in values:
        found |= table.get(value, set())
    return found
