"""What differs between two studies, stated and not judged.

Comparison here answers exactly one question: *what is not the same?* Field by
field, path by path, in a deterministic order.

**It never answers "which is better".** There is no score, no ranking, no winner,
no ``best``, no ``argmax`` and nowhere to put one. That is not an omission to be
filled in later; it is the boundary. A recording layer that could rank would be
consulted for rankings, and a ranking produced by the archive is a selection made
by the archive - after the fact, over every study it happens to hold, with no
trial count and no correction. Module 021 records how many candidates a search
tried precisely so that a later layer can correct for having tried them; a
leaderboard assembled here would be a search nobody counted.

**Every difference carries its path.** ``parameters.fast`` rather than
"parameters differ". A comparison that says two configurations differ without
saying where is a comparison that has to be redone by hand.

**Order is fixed and total.** Sections in declaration order, paths sorted inside
each. Two processes comparing the same pair produce the same list, byte for byte,
which is what makes a comparison quotable in a report.

**Absent is not zero.** A field present on one side and missing on the other is
``ADDED`` or ``REMOVED``, never ``CHANGED`` against an invented default. A run
with no declared seed and a run with seed ``0`` differ, and this says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import DifferenceKind
from aqrp.experiments.serialization import sorted_mapping
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.experiments.record import ResearchRecord
    from aqrp.experiments.run import RunRecord
    from aqrp.experiments.spec import ExperimentSpec

__all__ = [
    "COMPARISON_NOTE",
    "SPEC_SECTIONS",
    "ExperimentComparison",
    "FieldDifference",
    "compare_experiments",
    "compare_records",
    "compare_runs",
    "diff_payload",
]

#: Printed on every comparison. On the artefact rather than in the documentation,
#: because the artefact is what gets quoted.
COMPARISON_NOTE: Final[str] = (
    "This comparison describes differences. It does not rank, score or select. "
    "No experiment here is better than another; two studies that differ in their "
    "costs, their sample or their parameter set produced numbers that are not "
    "comparable at all, and deciding which is preferable is a research judgement "
    "made by a person and recorded as a note."
)

#: The sections two specifications are compared across, in reading order.
SPEC_SECTIONS: Final[tuple[str, ...]] = (
    "question",
    "dataset",
    "strategy",
    "parameters",
    "execution",
    "portfolio",
    "statistics",
    "validation",
    "robustness",
    "optimization",
    "seed",
    "code",
    "environment",
    "provenance",
    "tags",
    "metadata",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FieldDifference:
    """One place where two records are not the same.

    Attributes:
        section: Which part of the record - ``parameters``, ``execution``.
        path: The dotted path inside that section.
        kind: Added, removed or changed.
        left: The value on the left, or ``None`` when absent.
        right: The value on the right, or ``None`` when absent.

    Example:
        >>> str(
        ...     FieldDifference(
        ...         section="parameters",
        ...         path="fast",
        ...         kind=DifferenceKind.CHANGED,
        ...         left=20,
        ...         right=50,
        ...     )
        ... )
        'parameters.fast: 20 -> 50'
    """

    section: str
    path: str
    kind: DifferenceKind
    left: Any = None
    right: Any = None

    def describe(self) -> dict[str, Any]:
        """Return the difference as a JSON-ready mapping."""
        return {
            "section": self.section,
            "path": self.path,
            "kind": self.kind.value,
            "left": self.left,
            "right": self.right,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        location = f"{self.section}.{self.path}" if self.path else self.section
        match self.kind:
            case DifferenceKind.ADDED:
                return f"{location}: (absent) -> {self.right!r}"
            case DifferenceKind.REMOVED:
                return f"{location}: {self.left!r} -> (absent)"
            case _:
                return f"{location}: {self.left!r} -> {self.right!r}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ExperimentComparison:
    """The complete set of differences between two records.

    Attributes:
        left_id: The identifier of the left-hand record.
        right_id: The identifier of the right-hand record.
        differences: Every difference, in section then path order.
        sections: The sections that were compared, whether or not they differed.
            Recorded so a reader can tell "the same" from "not looked at".
        notes: Standing caveats, including :data:`COMPARISON_NOTE`.

    Example:
        >>> comparison = ExperimentComparison(left_id="a", right_id="b")
        >>> comparison.is_identical
        True
    """

    left_id: str
    right_id: str
    differences: tuple[FieldDifference, ...] = ()
    sections: tuple[str, ...] = ()
    notes: tuple[str, ...] = (COMPARISON_NOTE,)

    @property
    def is_identical(self) -> bool:
        """Return whether the two records differ nowhere that was compared."""
        return not self.differences

    def by_section(self, section: str) -> tuple[FieldDifference, ...]:
        """Return the differences within one section.

        Args:
            section: The section name.

        Returns:
            Its differences, in path order.
        """
        return tuple(item for item in self.differences if item.section == section)

    def sections_differing(self) -> tuple[str, ...]:
        """Return the sections that hold at least one difference, in order."""
        differing = {item.section for item in self.differences}
        return tuple(item for item in self.sections if item in differing)

    def counts(self) -> dict[str, int]:
        """Return how many differences of each kind there are."""
        return {
            kind.value: sum(1 for item in self.differences if item.kind is kind)
            for kind in DifferenceKind
        }

    def fingerprint(self) -> str:
        """Return the digest of this comparison.

        Returns:
            A digest over the two identifiers and every difference. Deterministic,
            so a comparison quoted in a report can be checked against a re-run of
            it.
        """
        return hash_value(
            {
                "left": self.left_id,
                "right": self.right_id,
                "differences": [item.describe() for item in self.differences],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the comparison as a JSON-ready mapping."""
        return {
            "left_id": self.left_id,
            "right_id": self.right_id,
            "identical": self.is_identical,
            "sections_compared": list(self.sections),
            "sections_differing": list(self.sections_differing()),
            "difference_count": len(self.differences),
            "counts": self.counts(),
            "differences": [item.describe() for item in self.differences],
            "notes": list(self.notes),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Return the comparison as a JSON document."""
        return dump_json(self.describe(), indent=indent)

    def lines(self) -> tuple[str, ...]:
        """Return the comparison as lines, for a terminal."""
        if self.is_identical:
            return (f"{self.left_id} and {self.right_id} are identical across every section",)
        return (
            f"{self.left_id} -> {self.right_id}",
            *(f"  {item}" for item in self.differences),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.is_identical:
            return f"{self.left_id} == {self.right_id} (no differences)"
        return f"{self.left_id} vs {self.right_id}: {len(self.differences)} difference(s)"


def diff_payload(
    left: Any,
    right: Any,
    *,
    section: str,
    path: str = "",
) -> tuple[FieldDifference, ...]:
    """Return the differences between two canonical payloads.

    Walks mappings key by key and compares everything else by equality. Sequences
    are compared whole rather than element by element on purpose: a list in a
    research configuration is almost always an ordered declaration - the fold
    boundaries, the objective priorities - and reporting "element 3 changed" for a
    list somebody re-ordered would be noise where "the list changed" is the fact.

    Args:
        left: The left-hand value.
        right: The right-hand value.
        section: The section these belong to.
        path: The dotted path so far.

    Returns:
        The differences, in path order.

    Example:
        >>> diffs = diff_payload({"a": 1}, {"a": 2, "b": 3}, section="parameters")
        >>> [str(item) for item in diffs]
        ['parameters.a: 1 -> 2', 'parameters.b: (absent) -> 3']
    """
    if isinstance(left, dict) and isinstance(right, dict):
        found: list[FieldDifference] = []
        for key in sorted(set(left) | set(right)):
            child = f"{path}.{key}" if path else str(key)
            if key not in left:
                found.append(
                    FieldDifference(
                        section=section,
                        path=child,
                        kind=DifferenceKind.ADDED,
                        right=right[key],
                    )
                )
            elif key not in right:
                found.append(
                    FieldDifference(
                        section=section,
                        path=child,
                        kind=DifferenceKind.REMOVED,
                        left=left[key],
                    )
                )
            else:
                found.extend(diff_payload(left[key], right[key], section=section, path=child))
        return tuple(found)
    if left == right:
        return ()
    return (
        FieldDifference(
            section=section,
            path=path,
            kind=DifferenceKind.CHANGED,
            left=left,
            right=right,
        ),
    )


def _spec_sections(spec: ExperimentSpec) -> dict[str, Any]:
    """Return a specification arranged into comparable sections.

    Args:
        spec: The specification.

    Returns:
        Section name to payload, covering everything a reader would ask about.
    """
    return {
        "question": {"objective": spec.objective, "hypothesis": spec.hypothesis},
        "dataset": {"id": spec.dataset_id, "version": spec.dataset_version},
        "strategy": {"id": spec.strategy_id, "fingerprint": spec.strategy_fingerprint},
        "parameters": sorted_mapping(spec.parameters),
        "execution": sorted_mapping(spec.execution),
        "portfolio": sorted_mapping(spec.portfolio),
        "statistics": sorted_mapping(spec.statistics),
        "validation": sorted_mapping(spec.validation),
        "robustness": sorted_mapping(spec.robustness),
        "optimization": sorted_mapping(spec.optimization),
        "seed": spec.seed,
        "code": spec.code_version.to_dict(),
        "environment": spec.environment.to_dict(),
        "provenance": {
            "producer_module": spec.provenance.producer_module,
            "producer_version": spec.provenance.producer_version,
            "fingerprint": spec.provenance.fingerprint(),
        },
        "tags": list(spec.tags),
        "metadata": sorted_mapping(spec.metadata),
    }


def compare_experiments(
    left: ExperimentSpec,
    right: ExperimentSpec,
    *,
    sections: Sequence[str] | None = None,
) -> ExperimentComparison:
    """Compare two experiment specifications.

    Args:
        left: The first specification.
        right: The second.
        sections: Restrict the comparison to these sections; every section by
            default. The result records which were compared, so a restricted
            comparison can never be mistaken for a complete one.

    Returns:
        The differences, in section then path order. No section is weighted, no
        difference is called significant, and there is no verdict.

    Example:
        >>> from aqrp.experiments.spec import ExperimentSpec
        >>> first = ExperimentSpec(objective="q", parameters={"fast": 20})
        >>> second = ExperimentSpec(objective="q", parameters={"fast": 50})
        >>> [str(item) for item in compare_experiments(first, second).differences]
        ['parameters.fast: 20 -> 50']
    """
    wanted = tuple(sections) if sections is not None else SPEC_SECTIONS
    left_sections = _spec_sections(left)
    right_sections = _spec_sections(right)
    differences: list[FieldDifference] = []
    for name in wanted:
        differences.extend(
            diff_payload(left_sections.get(name), right_sections.get(name), section=name)
        )
    return ExperimentComparison(
        left_id=left.experiment_version,
        right_id=right.experiment_version,
        differences=tuple(differences),
        sections=wanted,
    )


def compare_runs(left: RunRecord, right: RunRecord) -> ExperimentComparison:
    """Compare two runs.

    Args:
        left: The first run.
        right: The second.

    Returns:
        The differences across the specification each executed, the attempt, the
        lifecycle state, the inputs and outputs, the metrics and the problem lists.

        Metric differences are reported as differences and nothing more. That two
        runs produced Sharpe ratios of 1.1 and 1.4 is stated; which is preferable
        is not, because it depends on the sample, the costs, the trial count and
        the question - none of which a diff can see.
    """
    sections = ("experiment", "attempt", "state", "inputs", "outputs", "metrics", "problems")
    left_payload = {
        "experiment": {"id": left.experiment_id, "version": left.experiment_version},
        "attempt": left.attempt,
        "state": left.state.value,
        "inputs": list(left.input_artifact_ids),
        "outputs": list(left.output_artifact_ids),
        "metrics": sorted_mapping(left.metrics),
        "problems": {"warnings": list(left.warnings), "errors": list(left.errors)},
    }
    right_payload = {
        "experiment": {"id": right.experiment_id, "version": right.experiment_version},
        "attempt": right.attempt,
        "state": right.state.value,
        "inputs": list(right.input_artifact_ids),
        "outputs": list(right.output_artifact_ids),
        "metrics": sorted_mapping(right.metrics),
        "problems": {"warnings": list(right.warnings), "errors": list(right.errors)},
    }
    differences: list[FieldDifference] = []
    for name in sections:
        differences.extend(
            diff_payload(left_payload.get(name), right_payload.get(name), section=name)
        )
    return ExperimentComparison(
        left_id=left.run_id,
        right_id=right.run_id,
        differences=tuple(differences),
        sections=sections,
    )


def compare_records(left: ResearchRecord, right: ResearchRecord) -> ExperimentComparison:
    """Compare two complete ledger entries.

    Args:
        left: The first record.
        right: The second.

    Returns:
        Every difference in the specification, the run, the artefacts, the
        reproducibility envelope, the lineage and the notes. Artefacts are compared
        by role and by digest: two records whose ``performance`` artefacts have
        different digests measured different things, and that is the fact worth
        reporting - not which numbers were larger.
    """
    spec_comparison = compare_experiments(left.experiment, right.experiment)
    run_comparison = compare_runs(left.run, right.run)
    extra_sections = ("artifacts", "reproducibility", "lineage", "notes")
    left_extra: Mapping[str, Any] = {
        "artifacts": _artifact_view(left),
        "reproducibility": left.manifest.assess().describe(),
        "lineage": {"fingerprint": left.lineage.fingerprint(), "edges": len(left.lineage)},
        "notes": {item.note_id: item.body for item in left.notes},
    }
    right_extra: Mapping[str, Any] = {
        "artifacts": _artifact_view(right),
        "reproducibility": right.manifest.assess().describe(),
        "lineage": {"fingerprint": right.lineage.fingerprint(), "edges": len(right.lineage)},
        "notes": {item.note_id: item.body for item in right.notes},
    }
    differences = [*spec_comparison.differences, *run_comparison.differences]
    for name in extra_sections:
        differences.extend(diff_payload(left_extra.get(name), right_extra.get(name), section=name))
    return ExperimentComparison(
        left_id=left.record_id,
        right_id=right.record_id,
        differences=tuple(differences),
        sections=(*spec_comparison.sections, *run_comparison.sections, *extra_sections),
    )


def _artifact_view(record: ResearchRecord) -> dict[str, Any]:
    """Return a record's artefacts arranged for comparison.

    Args:
        record: The record.

    Returns:
        Roles mapped to digests, and every artefact identifier mapped to its type
        and digest. Both, because a role that moved to a different artefact and an
        artefact whose content changed are different events.
    """
    return {
        "roles": {role: record.roles[role] for role in sorted(record.roles)},
        "items": {
            item.artifact_id: {
                "type": item.artifact_type.value,
                "digest": item.content_digest,
                "producer": item.producer_module,
            }
            for item in record.artifacts
        },
    }
