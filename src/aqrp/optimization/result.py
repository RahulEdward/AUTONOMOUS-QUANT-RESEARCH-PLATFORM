"""Everything one optimisation did, including the parts nobody wants to quote.

An :class:`OptimizationResult` is the whole record: the identity, the specification
it ran under, **every** candidate, the selection, the termination reason, the search
statistics a multiple-testing correction needs, the warnings, and two standing
limitations printed on every document.

**Every candidate is here, not only the good ones.** The successes, the infeasible
ones with the constraint they broke, the invalid ones with the configuration the
strategy refused, the failures with their stage and their reason, the duplicates that
were skipped. A search that reported its winner and discarded the rest would be
publishing the one number selection bias acts on, with the evidence of the bias
removed.

**The search statistics are the point of the module.** How many candidates were
generated, how many evaluated, how many distinct configurations, how many objective
and constraint evaluations, over which segments, under which gates, with which
test-access policy, from which seed. Every one of those is a precondition for the
corrections a later module will apply, and none of them can be reconstructed
afterwards from a table of the best results.

**No significance claim is made, anywhere.** This module applies no multiple-testing
correction, computes no deflated Sharpe ratio, estimates no probability of backtest
overfitting and produces no p-value. It records the trial count honestly and leaves
the inference to the layer that owns it - exactly as Module 020 records its trial
count and leaves it alone. :data:`MULTIPLE_TESTING_NOTE` and
:data:`DATA_SNOOPING_NOTE` say so on the artefact rather than in documentation,
because the artefact is what gets quoted.

**A best candidate's raw Sharpe ratio is not an unbiased estimate of anything.** It
is the maximum of however many draws the search took, and the result says how many.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.enums import CandidateStatus
from aqrp.utils.hashing import hash_value
from aqrp.utils.serialization import dump_json

if TYPE_CHECKING:
    from aqrp.optimization.candidate import CandidateResult
    from aqrp.optimization.enums import TerminationReason
    from aqrp.optimization.identity import OptimizationIdentity
    from aqrp.optimization.selection import Selection
    from aqrp.optimization.spec import OptimizationSpec

__all__ = [
    "DATA_SNOOPING_NOTE",
    "HELD_OUT_NOTE",
    "MULTIPLE_TESTING_NOTE",
    "ExecutionMetadata",
    "OptimizationResult",
    "SearchStatistics",
]

#: Printed on every result. The count is recorded; nothing is adjusted on the
#: strength of it, and this module makes no significance claim of any kind.
MULTIPLE_TESTING_NOTE: Final[str] = (
    "No multiple-testing correction is applied. This run evaluated the number of "
    "candidates recorded in its search statistics, and the selected candidate's "
    "metrics are the maximum over that many trials rather than an unbiased estimate "
    "of anything. Deflated Sharpe ratios, the probability of backtest overfitting "
    "and family-wise corrections belong to a later module and are deliberately not "
    "computed here."
)

#: Printed on every result. Optimisation is the mechanism data snooping works
#: through, so the artefact states it rather than assuming the reader will.
DATA_SNOOPING_NOTE: Final[str] = (
    "An optimisation result is evidence about a search, not about a strategy. The "
    "search space, the objectives, the constraints, the evaluation protocol and the "
    "budget were all chosen by the caller, and a space narrowed after seeing which "
    "values did well is indistinguishable, in this document, from one written down "
    "in advance."
)

#: Printed on every result whose protocol declared a held-out segment.
HELD_OUT_NOTE: Final[str] = (
    "A measurement marked held out took no part in any objective, constraint, "
    "early-stopping rule or selection. It is reported once and is not a "
    "re-usable evaluation surface: a test segment consulted twice is a validation "
    "segment."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionMetadata:
    """When and how the run happened, and nothing the numbers depend on.

    Held separately from the result's substance and excluded from every fingerprint.
    A reader wants to know a result is four months old; a cache and a comparison must
    not.

    Attributes:
        created_at: When the run finished, UTC.
        duration_ms: How long it took, in milliseconds.
        parallel_width: How many evaluations ran at once. Recorded and in no
            identity: it changes when work happened and nothing else.
        cache: What the evaluation cache did, when one was supplied.
        engine_version: The optimisation engine's version.
        searcher: What the searcher was and what it did.
        platform_version: The platform's version.

    Example:
        >>> ExecutionMetadata(parallel_width=4).parallel_width
        4
    """

    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    duration_ms: float = 0.0
    parallel_width: int = 1
    cache: dict[str, Any] = field(default_factory=dict)
    engine_version: str = ""
    searcher: dict[str, Any] = field(default_factory=dict)
    platform_version: str = ""

    def describe(self) -> dict[str, Any]:
        """Return the metadata as a JSON-ready mapping."""
        return {
            "created_at": self.created_at.isoformat(),
            "duration_ms": round(self.duration_ms, 3),
            "parallel_width": self.parallel_width,
            "cache": dict(self.cache),
            "engine_version": self.engine_version,
            "searcher": dict(self.searcher),
            "platform_version": self.platform_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchStatistics:
    """What the search actually did, in the numbers a correction needs.

    Attributes:
        generated: How many candidates the searcher proposed.
        evaluated: How many were evaluated - which excludes duplicates and anything
            the budget cut short.
        distinct: How many distinct configurations were proposed.
        successes: How many were evaluated and satisfied every constraint.
        infeasible: How many were evaluated and broke at least one.
        failed: How many raised, timed out or could not be built.
        skipped: How many were never evaluated, and why is on each of them.
        duplicates: How many proposals repeated a configuration already seen.
        objective_evaluations: How many objective values were read in total.
        constraint_evaluations: How many constraint checks were made in total.
        cache_hits: How many measurements came from the cache rather than a run.
        segments_measured: How many segment measurements were taken.
        held_out_measured: How many of those were on a held-out segment.
        space_cardinality: How many configurations the space contains, or ``None``
            when it cannot be enumerated.
        seed: The run's recorded seed.
        searcher_id: Which searcher proposed the candidates.
        validation_policy: The Module 018 gate in force.
        robustness_policy: The Module 020 gate in force.
        test_access: What the run was permitted to do with a held-out segment.

    Example:
        >>> stats = SearchStatistics(generated=100, evaluated=96, distinct=96)
        >>> stats.coverage(space_size=200)
        0.48
    """

    generated: int = 0
    evaluated: int = 0
    distinct: int = 0
    successes: int = 0
    infeasible: int = 0
    failed: int = 0
    skipped: int = 0
    duplicates: int = 0
    objective_evaluations: int = 0
    constraint_evaluations: int = 0
    cache_hits: int = 0
    segments_measured: int = 0
    held_out_measured: int = 0
    space_cardinality: int | None = None
    seed: int = 0
    searcher_id: str = ""
    validation_policy: str = ""
    robustness_policy: str = ""
    test_access: str = ""

    def coverage(self, *, space_size: int | None = None) -> float | None:
        """Return the share of the space that was evaluated.

        Args:
            space_size: How many configurations the space contains; the recorded
                cardinality when omitted.

        Returns:
            The share, or ``None`` when the space cannot be enumerated - which is
            reported as unknown rather than as an estimate, because a coverage figure
            is exactly the kind of number that gets quoted as though it were exact.
        """
        total = space_size if space_size is not None else self.space_cardinality
        if not total:
            return None
        return round(self.evaluated / total, 6)

    def fingerprint(self) -> str:
        """Return the digest of what the search did.

        Returns:
            A hex digest over every count **except** the cache hits, which are an
            execution fact rather than a substantive one: a run served entirely from
            a cache did exactly what the run that filled it did, and two results that
            disagreed on that alone could not be compared.
        """
        described = self.describe()
        described.pop("cache_hits")
        return hash_value(described)

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping."""
        return {
            "generated": self.generated,
            "evaluated": self.evaluated,
            "distinct": self.distinct,
            "successes": self.successes,
            "infeasible": self.infeasible,
            "failed": self.failed,
            "skipped": self.skipped,
            "duplicates": self.duplicates,
            "objective_evaluations": self.objective_evaluations,
            "constraint_evaluations": self.constraint_evaluations,
            "cache_hits": self.cache_hits,
            "segments_measured": self.segments_measured,
            "held_out_measured": self.held_out_measured,
            "space_cardinality": self.space_cardinality,
            "coverage": self.coverage(),
            "seed": self.seed,
            "searcher_id": self.searcher_id,
            "validation_policy": self.validation_policy,
            "robustness_policy": self.robustness_policy,
            "test_access": self.test_access,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the statistics as lines, for a terminal."""
        coverage = self.coverage()
        return (
            f"generated {self.generated}, evaluated {self.evaluated}, distinct {self.distinct}",
            (
                f"success {self.successes}, infeasible {self.infeasible}, "
                f"failed {self.failed}, skipped {self.skipped}"
            ),
            (
                f"objective evaluations {self.objective_evaluations}, "
                f"constraint evaluations {self.constraint_evaluations}"
            ),
            f"coverage {'unknown' if coverage is None else f'{coverage:.2%}'}",
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationResult:
    """Everything one optimisation searched, found, refused and could not do.

    Attributes:
        identity: Which run this was.
        spec: What it was asked to do - space, searcher, seed, objectives,
            constraints, protocol, budget, stopping rules and selection policy.
        candidates: Every candidate result, in generation order. Generation order and
            never an order derived from what they produced, so that a reader sees the
            search rather than a league table.
        candidates_reference: Where the candidates are stored, when a caller
            persisted them elsewhere and the result carries a reference instead.
            Empty when the results are in hand. Never a silent truncation: a result
            either holds its candidates or says where they are.
        selection: What the declared policy chose, with the ranking keys.
        statistics: What the search did, in the numbers a correction needs.
        termination: Why the run stopped.
        warnings: What the run had to assume or could not do.
        notes: The standing limitations, embedded in every document.
        execution: When and how the run happened. Excluded from every fingerprint.

    Example:
        >>> from aqrp.optimization.enums import TerminationReason
        >>> from aqrp.optimization.evaluation import EvaluationSpec
        >>> from aqrp.optimization.identity import OptimizationIdentity
        >>> from aqrp.optimization.selection import Selection, SelectionPolicy
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> from aqrp.optimization.spec import OptimizationSpec
        >>> spec = OptimizationSpec(
        ...     space=SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=2, step=1),)),
        ...     evaluation=EvaluationSpec.single(dataset_id="ds-1"),
        ... )
        >>> result = OptimizationResult(
        ...     identity=OptimizationIdentity(
        ...         result_id="or-1",
        ...         config_id=spec.config_id,
        ...         space_id=spec.space.space_id,
        ...         searcher_id="grid",
        ...     ),
        ...     spec=spec,
        ...     selection=Selection(policy=SelectionPolicy()),
        ...     statistics=SearchStatistics(),
        ...     termination=TerminationReason.SEARCH_EXHAUSTED,
        ... )
        >>> result.candidate_count, result.selected
        (0, ())
    """

    identity: OptimizationIdentity
    spec: OptimizationSpec
    candidates: tuple[CandidateResult, ...] = ()
    candidates_reference: str = ""
    selection: Selection
    statistics: SearchStatistics
    termination: TerminationReason
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = (MULTIPLE_TESTING_NOTE, DATA_SNOOPING_NOTE)
    execution: ExecutionMetadata = field(default_factory=ExecutionMetadata)

    @property
    def result_id(self) -> str:
        """Return the deterministic identifier of this run."""
        return self.identity.result_id

    @property
    def candidate_count(self) -> int:
        """Return how many candidate results the run holds."""
        return len(self.candidates)

    @property
    def selected(self) -> tuple[str, ...]:
        """Return the selected candidate identifiers, in the policy's order."""
        return self.selection.selected

    @property
    def best(self) -> CandidateResult | None:
        """Return the first selected candidate, when the policy chose one.

        Returns:
            The candidate, or ``None`` when the policy selected nothing - which is
            what ``RETURN_ALL_FEASIBLE`` does, and is not a failure.
        """
        return self.candidate(self.selection.best) if self.selection.best else None

    def candidate(self, candidate_id: str) -> CandidateResult | None:
        """Return one candidate's result.

        Args:
            candidate_id: The identifier.

        Returns:
            The result, or ``None`` when the run does not hold it.
        """
        for item in self.candidates:
            if item.candidate_id == candidate_id:
                return item
        return None

    def of_status(self, status: CandidateStatus) -> tuple[CandidateResult, ...]:
        """Return every candidate with one status, in generation order.

        Args:
            status: The status.

        Returns:
            The candidates.
        """
        return tuple(item for item in self.candidates if item.status is status)

    @property
    def feasible(self) -> tuple[CandidateResult, ...]:
        """Return every candidate that satisfied every declared constraint."""
        return self.of_status(CandidateStatus.SUCCESS)

    @property
    def infeasible(self) -> tuple[CandidateResult, ...]:
        """Return every candidate that broke at least one declared constraint."""
        return self.of_status(CandidateStatus.INFEASIBLE)

    @property
    def failures(self) -> tuple[CandidateResult, ...]:
        """Return every candidate that failed rather than being merely infeasible."""
        return tuple(item for item in self.candidates if item.has_failed)

    @property
    def frontier(self) -> tuple[CandidateResult, ...]:
        """Return the non-dominated candidates, when the run declared two or more objectives."""
        return tuple(
            item for item in self.candidates if item.candidate_id in set(self.selection.frontier)
        )

    def held_out_measurements(self) -> tuple[tuple[str, str], ...]:
        """Return the candidate and segment of every held-out measurement taken.

        Returns:
            Candidate identifier and segment identifier pairs. Exposed so that a
            reader can see exactly which held-out figures exist - each of which took
            no part in any decision the run made.
        """
        return tuple(
            (item.candidate_id, measurement.segment_id)
            for item in self.candidates
            for measurement in item.held_out_measurements()
        )

    def counts(self) -> dict[str, int]:
        """Return how many candidates ended in each status."""
        return {status.value: len(self.of_status(status)) for status in CandidateStatus}

    def fingerprint(self) -> str:
        """Return the digest of this result.

        Returns:
            A hex digest over the identity, the specification, every candidate
            result, the selection, the search statistics and the termination reason.
            The execution metadata is excluded, so two identical runs an hour apart
            fingerprint alike.
        """
        return hash_value(
            {
                "identity": self.identity.result_id,
                "spec": self.spec.fingerprint(),
                "candidates": [item.fingerprint() for item in self.candidates],
                "selected": list(self.selection.selected),
                "statistics": self.statistics.fingerprint(),
                "termination": str(self.termination),
            }
        )

    def describe(self, *, candidates: int = 200) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping.

        Args:
            candidates: How many candidate records to include. The count is always
                reported in full, and a document that includes fewer than it holds
                says so in ``candidates_omitted`` - never silently.

        Returns:
            The whole result.
        """
        included = self.candidates[:candidates]
        return {
            "identity": self.identity.describe(),
            "spec": self.spec.describe(),
            "candidate_count": self.candidate_count,
            "candidates": [item.describe() for item in included],
            "candidates_omitted": max(self.candidate_count - len(included), 0),
            "candidates_reference": self.candidates_reference,
            "counts": self.counts(),
            "selection": self.selection.describe(),
            "statistics": self.statistics.describe(),
            "termination": str(self.termination),
            "held_out_measurements": [
                {"candidate_id": candidate, "segment_id": segment}
                for candidate, segment in self.held_out_measurements()
            ],
            "warnings": list(self.warnings),
            "notes": list(self.notes),
            "execution": self.execution.describe(),
            "fingerprint": self.fingerprint(),
        }

    def to_json(self, *, candidates: int = 200) -> str:
        """Return the result as a JSON document.

        Args:
            candidates: How many candidate records to include.

        Returns:
            The document, with both standing limitations embedded in it.
        """
        return dump_json(self.describe(candidates=candidates), indent=2)

    def lines(self, *, limit: int = 20) -> tuple[str, ...]:
        """Return the result as lines, for a terminal.

        Args:
            limit: How many candidates to render.

        Returns:
            The identity, the search statistics, the selection and the first
            candidates - with the termination reason, because a truncated search and
            a completed one produce the same table.
        """
        rows = [
            f"{self.result_id} ({self.identity.searcher_id}, seed {self.identity.seed})",
            *self.statistics.lines(),
            f"termination {self.termination.value}",
            f"selection   {self.selection}",
        ]
        rows.extend(f"  {item}" for item in self.candidates[:limit])
        if self.candidate_count > limit:
            rows.append(f"  ... {self.candidate_count - limit} more candidate(s)")
        return tuple(rows)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.result_id}: {self.candidate_count} candidate(s), "
            f"{len(self.feasible)} feasible, {self.selection.count} selected"
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"OptimizationResult(result_id={self.result_id!r}, "
            f"candidates={self.candidate_count}, termination={self.termination.value!r})"
        )
