"""One optimisation, completely specified, before anything is run.

An :class:`OptimizationSpec` is the whole declaration: the space, the searcher, the
seed, the objectives, the constraints, the evaluation protocol, the budget, the
early-stopping rules and the selection policy. It is a frozen value, it
fingerprints, and it is what ``optimization_config_id`` is derived from - so two
studies that claim to have done the same thing can be checked rather than believed.

**Everything that decides what the run is, is in here.** Nothing about the search
lives in a keyword argument to a method, in an environment variable or in an
analyser's default. A specification that cannot be resolved is refused at
construction, because a run's identity is computed from it and an unresolvable
specification would produce a record claiming to have optimised something nobody
stated.

**The cross-checks are the point of the type.** Each of the seven parts is valid on
its own; what this class adds is the checks that only make sense across them:

* an objective or a constraint may not name a segment the protocol does not
  declare, nor - and this is the one that matters - a **held-out** one;
* an early-stopping threshold may only watch an objective the run declares;
* a selection policy must have the inputs it needs: a K, a priority on every
  objective, a weight on every objective, two objectives for a frontier;
* a stochastic searcher must have a candidate budget, because a random search with
  no bound does not terminate;
* two objectives, or two constraints, may not share an identifier.

**The seed is always recorded, even when nothing draws from it.** A reader should
never have to work out whether a run was reproducible; the record says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.determinism import validate_seed
from aqrp.optimization.budget import BudgetSpec, StoppingSpec
from aqrp.optimization.errors import OptimizationConfigError
from aqrp.optimization.identity import CONFIG_ID_PREFIX
from aqrp.optimization.selection import SelectionPolicy
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.optimization.constraints import ConstraintSpec
    from aqrp.optimization.evaluation import EvaluationSpec
    from aqrp.optimization.objectives import ObjectiveSpec
    from aqrp.optimization.space import SearchSpace

__all__ = ["OptimizationSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationSpec:
    """Everything one optimisation run was asked to do.

    Attributes:
        space: What may vary.
        evaluation: Which data each candidate is measured on, and which of it the
            search may select against.
        searcher_id: Which searcher proposes the candidates.
        seed: The seed handed to the searcher. Recorded whether or not the searcher
            draws from it.
        objectives: What the run is asked to improve. May be empty, which produces a
            run that measures and records and selects nothing.
        constraints: What a candidate must satisfy to be selectable.
        budget: How much the run may spend.
        stopping: The explicitly configured early-stopping rules.
        selection: How the outcome is chosen.
        searcher_options: Options passed to the searcher, as JSON scalars so they
            fingerprint. Part of the identity: a searcher configured differently is a
            different search.
        name: A short human name for the study.
        description: One sentence saying what the study is for.

    Example:
        >>> from aqrp.datasets.enums import SplitRole
        >>> from aqrp.optimization.evaluation import EvaluationSpec
        >>> from aqrp.optimization.objectives import ObjectiveSpec
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> spec = OptimizationSpec(
        ...     space=SearchSpace(
        ...         parameters=(ParameterSpec.integer("period", low=10, high=30, step=10),)
        ...     ),
        ...     evaluation=EvaluationSpec.single(dataset_id="ds-1"),
        ...     objectives=(ObjectiveSpec.maximise("sharpe", metric_id="risk.sharpe"),),
        ... )
        >>> spec.config_id.startswith("oc-")
        True
        >>> spec.is_multi_objective
        False
    """

    space: SearchSpace
    evaluation: EvaluationSpec
    searcher_id: str = "grid"
    seed: int = 0
    objectives: tuple[ObjectiveSpec, ...] = ()
    constraints: tuple[ConstraintSpec, ...] = ()
    budget: BudgetSpec = field(default_factory=BudgetSpec)
    stopping: StoppingSpec = field(default_factory=StoppingSpec)
    selection: SelectionPolicy = field(default_factory=SelectionPolicy)
    searcher_options: dict[str, Any] = field(default_factory=dict)
    name: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the specification across its parts.

        Raises:
            OptimizationConfigError: If the searcher is unnamed, the seed is out of
                range, two objectives or two constraints share an identifier, a
                stopping threshold watches an objective the run does not declare, or
                the selection policy cannot be applied to the objectives.
            HeldOutAccessError: If an objective or a constraint names a held-out
                segment while the protocol forbids selecting against one.
        """
        if not self.searcher_id.strip():
            message = "an optimisation must name the searcher that proposes its candidates"
            raise OptimizationConfigError(message, context={"space_id": self.space.space_id})
        validate_seed(self.seed)
        self._check_unique()
        for objective in self.objectives:
            self.evaluation.require_selectable(
                objective.segment_id, purpose=f"objective {objective.objective_id!r}"
            )
        for constraint in self.constraints:
            self.evaluation.require_selectable(
                constraint.segment_id, purpose=f"constraint {constraint.constraint_id!r}"
            )
        declared = {item.objective_id for item in self.objectives}
        unknown = [
            rule.objective_id
            for rule in self.stopping.thresholds
            if rule.objective_id not in declared
        ]
        if unknown:
            message = "an early-stopping threshold watches an objective the run does not declare"
            raise OptimizationConfigError(
                message, context={"unknown": sorted(unknown), "declared": sorted(declared)}
            )
        self.selection.validate(self.objectives)

    def _check_unique(self) -> None:
        """Check that no two objectives or constraints share an identifier.

        Raises:
            OptimizationConfigError: If any identifier is used twice. Refused rather
                than de-duplicated: the second declaration would silently replace the
                first, and the record would name an objective the run did not use.
        """
        objectives = [item.objective_id for item in self.objectives]
        if len(set(objectives)) != len(objectives):
            message = "two objectives share an identifier"
            raise OptimizationConfigError(message, context={"objectives": objectives})
        constraints = [item.constraint_id for item in self.constraints]
        if len(set(constraints)) != len(constraints):
            message = "two constraints share an identifier"
            raise OptimizationConfigError(message, context={"constraints": constraints})

    @property
    def config_id(self) -> str:
        """Return the specification's deterministic identifier.

        Returns:
            The fingerprint under the ``oc-`` prefix. Two specifications asking for
            the same search over the same protocol under the same policies share it,
            whatever order they were written in.
        """
        return f"{CONFIG_ID_PREFIX}{self.fingerprint()}"

    @property
    def is_multi_objective(self) -> bool:
        """Return whether the run declares more than one objective."""
        return len(self.objectives) > 1

    @property
    def has_constraints(self) -> bool:
        """Return whether any constraint is declared."""
        return bool(self.constraints)

    def objective(self, objective_id: str) -> ObjectiveSpec | None:
        """Return one objective.

        Args:
            objective_id: The identifier.

        Returns:
            The objective, or ``None`` when the run does not declare it.
        """
        for item in self.objectives:
            if item.objective_id == objective_id:
                return item
        return None

    def constraint(self, constraint_id: str) -> ConstraintSpec | None:
        """Return one constraint.

        Args:
            constraint_id: The identifier.

        Returns:
            The constraint, or ``None`` when the run does not declare it.
        """
        for item in self.constraints:
            if item.constraint_id == constraint_id:
                return item
        return None

    def metric_ids(self) -> tuple[str, ...]:
        """Return every metric the run needs, sorted.

        Returns:
            The metrics named by the objectives and the constraints, together with
            any the protocol asked to be measured. What the engine passes to Module
            019, so that a run measures what it will read and a reader can see that
            a constraint on an unmeasured metric was not silently satisfied.
        """
        named = {item.metric_id for item in self.objectives}
        named.update(item.metric_id for item in self.constraints)
        named.update(self.evaluation.measured_metrics)
        return tuple(sorted(named))

    def fingerprint(self) -> str:
        """Return the digest identifying this specification.

        Returns:
            A hex digest over the space, the searcher and its options, the seed, the
            objectives, the constraints, the evaluation protocol, the budget, the
            stopping rules and the selection policy. The name and description are
            excluded, so renaming a study does not invalidate its record.
        """
        return hash_value(
            {
                "space": self.space.fingerprint(),
                "searcher_id": self.searcher_id,
                "searcher_options": {
                    key: repr(value) for key, value in sorted(self.searcher_options.items())
                },
                "seed": self.seed,
                "objectives": [item.fingerprint() for item in self.objectives],
                "constraints": [item.fingerprint() for item in self.constraints],
                "evaluation": self.evaluation.fingerprint(),
                "budget": self.budget.fingerprint(),
                "stopping": self.stopping.fingerprint(),
                "selection": self.selection.fingerprint(),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping."""
        return {
            "config_id": self.config_id,
            "name": self.name,
            "description": self.description,
            "searcher_id": self.searcher_id,
            "searcher_options": dict(self.searcher_options),
            "seed": self.seed,
            "space": self.space.describe(),
            "objectives": [item.describe() for item in self.objectives],
            "constraints": [item.describe() for item in self.constraints],
            "evaluation": self.evaluation.describe(),
            "budget": self.budget.describe(),
            "stopping": self.stopping.describe(),
            "selection": self.selection.describe(),
            "metrics": list(self.metric_ids()),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the specification as lines, for a terminal."""
        rows = [
            f"space      {self.space}",
            f"searcher   {self.searcher_id} (seed {self.seed})",
            f"budget     {self.budget}",
            f"selection  {self.selection}",
        ]
        rows.extend(f"objective  {item.objective_id}: {item}" for item in self.objectives)
        rows.extend(f"constraint {item.constraint_id}: {item}" for item in self.constraints)
        rows.extend(f"evaluation {line}" for line in self.evaluation.lines())
        return tuple(rows)

    def __str__(self) -> str:
        """Return a compact human rendering."""
        label = self.name or self.config_id
        return f"{label}: {self.searcher_id} over {len(self.space)} parameter(s)"
