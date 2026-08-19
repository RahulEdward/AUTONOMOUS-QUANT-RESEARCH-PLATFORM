"""How a run's winner - or its shortlist, or nothing at all - is chosen.

Selection is the last thing an optimisation does and the first thing anybody
quotes, so it is a **declared policy** rather than a convention. Five policies plus
the one that picks nothing, each with exactly the inputs it needs, each refusing to
run when those inputs are absent.

**No default policy picks a winner.** A specification that names no selection
policy gets :attr:`~aqrp.optimization.enums.SelectionKind.RETURN_ALL_FEASIBLE`:
every feasible candidate, in generation order, and no "best". A module that
returned a winner by default would be answering a question the caller did not ask,
under an objective the caller may not have stated.

**Only feasible candidates are ever selected.** An infeasible candidate keeps its
objective values - they are frequently the interesting ones - and can never be
chosen, whatever those values are. Nor can a failed, invalid, timed-out or skipped
one.

**A candidate whose objective is undefined is not ranked.** It is counted, and the
count appears on the selection, because "eleven of four hundred could not be
compared" is a fact about the search that a ranked table hides.

**Ties are broken deterministically and the keys are recorded.** The ranking key is
the tuple of direction-signed objective values, then any tie-break objectives the
caller named, and finally the candidate identifier - which is itself derived from
the configuration, so the ordering depends on nothing but the inputs. Two identical
runs on two machines produce the same shortlist in the same order, and the keys are
on the record so a reader can see why.

**The Pareto frontier drops nothing.** Every feasible candidate that no other
feasible candidate dominates is returned, unordered by any composite, because
choosing among them is the trade-off the caller has not yet made.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.optimization.enums import SelectionKind
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.optimization.objectives import scalarise
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.optimization.candidate import CandidateResult
    from aqrp.optimization.objectives import ObjectiveSpec

__all__ = ["RankedCandidate", "Selection", "SelectionPolicy", "dominates", "select"]

#: How many objectives a trade-off needs before there is one. Below this a
#: frontier is the maximum and a caller who meant that should say so.
_MULTI_OBJECTIVE: Final[int] = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectionPolicy:
    """How the run's outcome is chosen from its feasible candidates.

    Attributes:
        kind: Which policy.
        k: How many candidates a ``TOP_K`` policy returns.
        objective_id: Which objective a single-objective policy ranks by. Empty when
            the run declares exactly one, which is then unambiguous.
        tie_break: Objectives used, in order, to break ties before the candidate
            identifier does. Declared rather than assumed, because a tie broken by an
            objective nobody named is a second objective nobody recorded.
        description: One sentence saying why this policy.

    Example:
        >>> SelectionPolicy().kind
        <SelectionKind.RETURN_ALL_FEASIBLE: 'return_all_feasible'>
        >>> SelectionPolicy.top_k(3, objective_id="sharpe").k
        3
    """

    kind: SelectionKind = SelectionKind.RETURN_ALL_FEASIBLE
    k: int | None = None
    objective_id: str = ""
    tie_break: tuple[str, ...] = ()
    description: str = ""

    @classmethod
    def best(cls, *, objective_id: str = "") -> SelectionPolicy:
        """Return a policy selecting the single best feasible candidate.

        Args:
            objective_id: Which objective to rank by, empty when the run declares
                exactly one.

        Returns:
            The policy.
        """
        return cls(kind=SelectionKind.BEST_FEASIBLE, objective_id=objective_id)

    @classmethod
    def top_k(cls, k: int, *, objective_id: str = "") -> SelectionPolicy:
        """Return a policy selecting the best K feasible candidates.

        Args:
            k: How many to return. Explicit, always.
            objective_id: Which objective to rank by.

        Returns:
            The policy.
        """
        return cls(kind=SelectionKind.TOP_K, k=k, objective_id=objective_id)

    @classmethod
    def pareto(cls) -> SelectionPolicy:
        """Return a policy selecting the whole non-dominated frontier."""
        return cls(kind=SelectionKind.PARETO_FRONTIER)

    @classmethod
    def lexicographic(cls) -> SelectionPolicy:
        """Return a policy ordering by objective priority, highest priority first."""
        return cls(kind=SelectionKind.LEXICOGRAPHIC)

    @classmethod
    def weighted(cls) -> SelectionPolicy:
        """Return a policy ordering by the caller's weighted sum of objectives."""
        return cls(kind=SelectionKind.WEIGHTED_OBJECTIVE)

    def validate(self, objectives: Sequence[ObjectiveSpec]) -> None:
        """Check that the policy can be applied to a run's objectives.

        Args:
            objectives: The declared objectives.

        Raises:
            OptimizationConfigError: If the policy needs an objective and the run
                declares none; if a single-objective policy cannot tell which of
                several to use; if ``TOP_K`` has no positive K; if a Pareto policy
                has fewer than two objectives; if a lexicographic policy has an
                objective without a priority or two with the same one; if a weighted
                policy has an objective without a weight; or if a tie-break names an
                objective the run does not declare.
        """
        declared = {item.objective_id for item in objectives}
        if self.kind is SelectionKind.RETURN_ALL_FEASIBLE:
            return
        if not objectives:
            message = "this selection policy needs at least one objective"
            raise OptimizationConfigError(message, context={"kind": str(self.kind)})
        unknown = [name for name in self.tie_break if name not in declared]
        if unknown:
            message = "a tie-break names an objective the run does not declare"
            raise OptimizationConfigError(
                message, context={"unknown": unknown, "declared": sorted(declared)}
            )
        if self.kind in {SelectionKind.BEST_FEASIBLE, SelectionKind.TOP_K}:
            self._validate_single(objectives, declared)
        elif self.kind is SelectionKind.PARETO_FRONTIER:
            self._validate_pareto(objectives)
        elif self.kind is SelectionKind.LEXICOGRAPHIC:
            self._validate_lexicographic(objectives)
        else:
            self._validate_weighted(objectives)

    def _validate_single(self, objectives: Sequence[ObjectiveSpec], declared: set[str]) -> None:
        """Check a single-objective policy.

        Args:
            objectives: The declared objectives.
            declared: Their identifiers.

        Raises:
            OptimizationConfigError: If the objective is ambiguous or unknown, or if
                ``TOP_K`` has no positive K.
        """
        if not self.objective_id and len(objectives) != 1:
            message = "this policy ranks by one objective; name which one"
            raise OptimizationConfigError(
                message, context={"kind": str(self.kind), "objectives": sorted(declared)}
            )
        if self.objective_id and self.objective_id not in declared:
            message = "the selection policy names an objective the run does not declare"
            raise OptimizationConfigError(
                message,
                context={"objective_id": self.objective_id, "declared": sorted(declared)},
            )
        if self.kind is SelectionKind.TOP_K and (self.k is None or self.k <= 0):
            message = "a top-K selection requires an explicit, positive K"
            raise OptimizationConfigError(message, context={"k": self.k})

    @staticmethod
    def _validate_pareto(objectives: Sequence[ObjectiveSpec]) -> None:
        """Check a Pareto policy.

        Args:
            objectives: The declared objectives.

        Raises:
            OptimizationConfigError: If fewer than two objectives are declared. A
                frontier over one objective is the maximum, and a caller who meant
                that should say ``BEST_FEASIBLE`` so the record says it too.
        """
        if len(objectives) < _MULTI_OBJECTIVE:
            message = "a Pareto frontier needs at least two objectives"
            raise OptimizationConfigError(
                message, context={"objectives": [item.objective_id for item in objectives]}
            )

    @staticmethod
    def _validate_lexicographic(objectives: Sequence[ObjectiveSpec]) -> None:
        """Check a lexicographic policy.

        Args:
            objectives: The declared objectives.

        Raises:
            OptimizationConfigError: If any objective has no priority, or if two
                share one. A tie in priority is an ordering nobody stated.
        """
        missing = [item.objective_id for item in objectives if item.priority is None]
        if missing:
            message = "a lexicographic selection requires a priority on every objective"
            raise OptimizationConfigError(message, context={"without_priority": sorted(missing)})
        priorities = [item.priority for item in objectives]
        if len(set(priorities)) != len(priorities):
            message = "two objectives share a lexicographic priority"
            raise OptimizationConfigError(
                message,
                context={"priorities": {item.objective_id: item.priority for item in objectives}},
            )

    @staticmethod
    def _validate_weighted(objectives: Sequence[ObjectiveSpec]) -> None:
        """Check a weighted policy.

        Args:
            objectives: The declared objectives.

        Raises:
            OptimizationConfigError: If any objective has no weight.
        """
        missing = [item.objective_id for item in objectives if item.weight is None]
        if missing:
            message = "a weighted selection requires an explicit weight on every objective"
            raise OptimizationConfigError(message, context={"without_weight": sorted(missing)})

    def ranking_objectives(self, objectives: Sequence[ObjectiveSpec]) -> tuple[ObjectiveSpec, ...]:
        """Return the objectives this policy ranks by, in the order it applies them.

        Args:
            objectives: The declared objectives.

        Returns:
            For a single-objective policy: the named objective followed by the
            declared tie-breaks. For a lexicographic policy: every objective in
            priority order. For a Pareto or weighted policy: every objective, whose
            order does not affect the outcome but is fixed so the recorded keys are
            stable.
        """
        by_id = {item.objective_id: item for item in objectives}
        if self.kind in {SelectionKind.BEST_FEASIBLE, SelectionKind.TOP_K}:
            primary = by_id[self.objective_id] if self.objective_id else objectives[0]
            return (
                primary,
                *(by_id[name] for name in self.tie_break if name != primary.objective_id),
            )
        if self.kind is SelectionKind.LEXICOGRAPHIC:
            return tuple(
                sorted(objectives, key=lambda item: (item.priority or 0, item.objective_id))
            )
        return tuple(objectives)

    def fingerprint(self) -> str:
        """Return the digest identifying this policy."""
        return hash_value(
            {
                "kind": str(self.kind),
                "k": self.k,
                "objective_id": self.objective_id,
                "tie_break": list(self.tie_break),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping."""
        return {
            "kind": str(self.kind),
            "k": self.k,
            "objective_id": self.objective_id,
            "tie_break": list(self.tie_break),
            "description": self.description,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        suffix = f" k={self.k}" if self.k else ""
        target = f" by {self.objective_id}" if self.objective_id else ""
        return f"{self.kind.value}{target}{suffix}"


@dataclass(frozen=True, slots=True, kw_only=True)
class RankedCandidate:
    """One candidate's place in a ranking, with the keys that put it there.

    Attributes:
        candidate_id: Which candidate.
        rank: Its position, from zero.
        keys: The direction-signed values the ordering used, in the order applied.
        values: The raw values behind those keys, by objective identifier.

    Example:
        >>> RankedCandidate(candidate_id="cd-1", rank=0, keys=(1.5,)).rank
        0
    """

    candidate_id: str
    rank: int
    keys: tuple[float, ...] = ()
    values: dict[str, float | None] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        """Return the ranking entry as a JSON-ready mapping."""
        return {
            "candidate_id": self.candidate_id,
            "rank": self.rank,
            "keys": list(self.keys),
            "values": dict(self.values),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Selection:
    """What a policy chose, and what it could not consider.

    Attributes:
        policy: The policy applied.
        selected: The chosen candidates, in the policy's order.
        ranking: Every ranked candidate with its keys, so the ordering is auditable.
        frontier: The non-dominated candidates, present whenever the run declared
            two or more objectives - under every policy, not only the Pareto one,
            because a caller who scalarised is entitled to see what the trade-off
            looked like.
        not_comparable: Feasible candidates whose objectives were not all defined,
            and which therefore could not be ranked.
        notes: What the selection had to leave out, in words.

    Example:
        >>> Selection(policy=SelectionPolicy()).count
        0
    """

    policy: SelectionPolicy
    selected: tuple[str, ...] = ()
    ranking: tuple[RankedCandidate, ...] = ()
    frontier: tuple[str, ...] = ()
    not_comparable: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        """Return how many candidates were selected."""
        return len(self.selected)

    @property
    def best(self) -> str:
        """Return the winning candidate's identifier, when the policy chose one.

        Returns:
            The first selected candidate under a policy that ranks, and an **empty
            string** under ``RETURN_ALL_FEASIBLE`` and ``PARETO_FRONTIER`` - neither
            of which chooses a winner. A frontier's first entry is first only because
            it was generated first, and returning it here would manufacture a
            preference the caller deliberately did not express.
        """
        if self.policy.kind in {SelectionKind.RETURN_ALL_FEASIBLE, SelectionKind.PARETO_FRONTIER}:
            return ""
        return self.selected[0] if self.selected else ""

    def describe(self) -> dict[str, Any]:
        """Return the selection as a JSON-ready mapping."""
        return {
            "policy": self.policy.describe(),
            "selected": list(self.selected),
            "count": self.count,
            "best": self.best,
            "ranking": [item.describe() for item in self.ranking],
            "frontier": list(self.frontier),
            "not_comparable": list(self.not_comparable),
            "notes": list(self.notes),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.policy.kind.value}: {self.count} selected"


def dominates(
    left: CandidateResult, right: CandidateResult, objectives: Sequence[ObjectiveSpec]
) -> bool:
    """Return whether one candidate dominates another under every objective.

    Args:
        left: The candidate that may dominate.
        right: The candidate that may be dominated.
        objectives: The objectives, whose declared directions orient the comparison.

    Returns:
        ``True`` when ``left`` is at least as good on every objective and strictly
        better on one. A candidate whose objectives are not all defined never
        dominates and is never dominated - it is not comparable, and it is counted
        as such rather than being ranked last.
    """
    left_values = _signed(left, objectives)
    right_values = _signed(right, objectives)
    if left_values is None or right_values is None:
        return False
    better = False
    for first, second in zip(left_values, right_values, strict=True):
        if first < second:
            return False
        if first > second:
            better = True
    return better


def _signed(
    result: CandidateResult, objectives: Sequence[ObjectiveSpec]
) -> tuple[float, ...] | None:
    """Return a candidate's direction-signed objective values.

    Args:
        result: The candidate result.
        objectives: The objectives, in the order the values are wanted.

    Returns:
        The signed values, or ``None`` when any objective is not defined for the
        candidate.
    """
    values: list[float] = []
    for objective in objectives:
        found = result.objective(objective.objective_id)
        if found is None or found.signed_value is None:
            return None
        values.append(found.signed_value)
    return tuple(values)


def _frontier(
    results: Sequence[CandidateResult], objectives: Sequence[ObjectiveSpec]
) -> tuple[str, ...]:
    """Return the non-dominated candidates, in generation order.

    Args:
        results: The feasible, comparable candidates.
        objectives: The objectives.

    Returns:
        The identifiers of every candidate no other candidate dominates.
    """
    return tuple(
        item.candidate_id
        for item in results
        if not any(dominates(other, item, objectives) for other in results)
    )


def select(
    policy: SelectionPolicy,
    objectives: Sequence[ObjectiveSpec],
    results: Sequence[CandidateResult],
) -> Selection:
    """Apply a selection policy to a run's candidates.

    Args:
        policy: The declared policy.
        objectives: The declared objectives.
        results: Every candidate result, in generation order.

    Returns:
        The selection: which candidates were chosen, the ranking keys that chose
        them, the Pareto frontier when there is more than one objective, and the
        feasible candidates that could not be compared at all.

    Raises:
        OptimizationConfigError: If the policy cannot be applied to these
            objectives. Normally impossible by the time this is called, because
            :class:`~aqrp.optimization.spec.OptimizationSpec` validates the pair when
            it is built - but the check is repeated here so the function is safe to
            call on its own.
    """
    policy.validate(objectives)
    feasible = [item for item in results if item.is_feasible]
    if policy.kind is SelectionKind.RETURN_ALL_FEASIBLE:
        return Selection(
            policy=policy,
            selected=tuple(item.candidate_id for item in feasible),
            frontier=_frontier(
                [item for item in feasible if _signed(item, objectives) is not None], objectives
            )
            if len(objectives) >= _MULTI_OBJECTIVE
            else (),
            notes=("no selection policy was supplied, so no winner was chosen",),
        )
    ordering = policy.ranking_objectives(objectives)
    comparable = [item for item in feasible if _signed(item, ordering) is not None]
    not_comparable = tuple(
        item.candidate_id for item in feasible if _signed(item, ordering) is None
    )
    frontier = _frontier(comparable, objectives) if len(objectives) >= _MULTI_OBJECTIVE else ()
    if policy.kind is SelectionKind.PARETO_FRONTIER:
        return Selection(
            policy=policy,
            selected=frontier,
            ranking=_ranked(comparable, ordering),
            frontier=frontier,
            not_comparable=not_comparable,
            notes=("every non-dominated candidate is returned; none is preferred",),
        )
    ranking = _ranked(
        comparable, ordering, weighted=policy.kind is SelectionKind.WEIGHTED_OBJECTIVE
    )
    chosen = [item.candidate_id for item in ranking]
    if policy.kind is SelectionKind.BEST_FEASIBLE:
        chosen = chosen[:1]
    elif policy.kind is SelectionKind.TOP_K:
        chosen = chosen[: policy.k or 0]
    return Selection(
        policy=policy,
        selected=tuple(chosen),
        ranking=ranking,
        frontier=frontier,
        not_comparable=not_comparable,
    )


def _ranked(
    results: Sequence[CandidateResult],
    objectives: Sequence[ObjectiveSpec],
    *,
    weighted: bool = False,
) -> tuple[RankedCandidate, ...]:
    """Order candidates and record the keys that ordered them.

    Args:
        results: The comparable candidates.
        objectives: The objectives, in the order the ranking applies them.
        weighted: Whether to rank by the caller's weighted sum rather than by the
            objectives in sequence.

    Returns:
        The ranking, best first. Ties are broken by the candidate identifier, which
        is derived from the configuration alone - so the order depends on nothing
        but the inputs, and a parallel run produces the same table as a sequential
        one.
    """
    scored: list[tuple[tuple[float, ...], str, CandidateResult]] = []
    for item in results:
        if weighted:
            score = scalarise(objectives, {value.objective_id: value for value in item.objectives})
            if score.value is None:
                continue
            keys: tuple[float, ...] = (score.value,)
        else:
            signed = _signed(item, objectives)
            if signed is None:
                continue
            keys = signed
        scored.append((keys, item.candidate_id, item))
    scored.sort(key=lambda entry: ([-value for value in entry[0]], entry[1]))
    return tuple(
        RankedCandidate(
            candidate_id=identifier,
            rank=rank,
            keys=keys,
            values={
                objective.objective_id: (
                    found.value if (found := item.objective(objective.objective_id)) else None
                )
                for objective in objectives
            },
        )
        for rank, (keys, identifier, item) in enumerate(scored)
    )
