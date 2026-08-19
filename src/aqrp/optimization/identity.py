"""Which optimisation this was, derived from its inputs alone.

An optimisation result is worth storing only if two runs that searched the same
space in the same way over the same data can be recognised as the same answer, and
only if a run that searched something *different* can never be mistaken for it.
That needs identities, and every one of them comes from the inputs rather than from
the outputs or from the clock.

**Five identifiers, each answering a question a caller actually asks.**

``search_space_id`` - "over what?" Every parameter, every domain, every activation
condition. Asked without reference to any particular run, when checking whether two
studies searched the same thing. Derived in :mod:`aqrp.optimization.space`, because
the space owns it.

``optimization_config_id`` - "under which specification?" The space, the searcher,
the seed, the objectives, the constraints, the evaluation protocol, the budget, the
stopping rules and the selection policy. Everything that decides what the run *is*,
and nothing about what it found.

``candidate_id`` - "which configuration?" The space and the resolved values, and
nothing else. Deliberately independent of the run: the same configuration proposed
by a grid today and by a random search tomorrow is one candidate with one
identifier, which is what makes a cross-run cache possible and what lets a later
module recognise that two studies tried the same thing.

``evaluation_id`` - "which measurement of it?" The candidate, the segment - and
therefore the dataset identity and version - the strategy, the statistics
conventions, the execution configuration, the gate policies and the engine version.
This is the cache key, and every component of it is there because changing it
changes the numbers.

``optimization_result_id`` - "which run?" The specification, the context the run
executed in, and the engine version.

**Time is not in any of them.** A result records when it was produced; that
timestamp is excluded from every identity and every fingerprint, so a run can be
looked up before it happens - which is exactly when a cache needs it.

**The measured values are not in any of them either.** Two runs over the same
inputs produce the same values, so including them would add nothing, and an
identity that depended on its own contents could not be computed in advance.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.optimization.evaluation import EvaluationSegment
    from aqrp.optimization.space import Configuration
    from aqrp.optimization.spec import OptimizationSpec

__all__ = [
    "CANDIDATE_ID_PREFIX",
    "CONFIG_ID_PREFIX",
    "EVALUATION_ID_PREFIX",
    "OPTIMIZATION_ENGINE_VERSION",
    "RESULT_ID_PREFIX",
    "OptimizationIdentity",
    "candidate_id",
    "derive_identity",
    "evaluation_id",
]

#: The optimisation engine's own version. Bumped when a change to this package
#: could alter what a run produces for an unchanged specification over unchanged
#: data: a change to how a grid enumerates, how a sample is drawn from a seed, how
#: feasibility is decided or how a selection is ranked. It is in every identity and
#: in every cache key, so a result produced by a different engine is never mistaken
#: for one produced by this.
OPTIMIZATION_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every optimisation specification identifier.
CONFIG_ID_PREFIX: Final[str] = "oc-"

#: Prefix on every candidate identifier.
CANDIDATE_ID_PREFIX: Final[str] = "cd-"

#: Prefix on every candidate-evaluation identifier.
EVALUATION_ID_PREFIX: Final[str] = "ev-"

#: Prefix on every optimisation result identifier.
RESULT_ID_PREFIX: Final[str] = "or-"


def candidate_id(
    configuration: Configuration, *, engine_version: str = OPTIMIZATION_ENGINE_VERSION
) -> str:
    """Return the deterministic identifier of one candidate.

    Args:
        configuration: The resolved point in the space.
        engine_version: This package's version, overridable so a caller can prove
            the version reaches the identity.

    Returns:
        The fingerprint under the ``cd-`` prefix.

        The searcher, the generation index and the run are all excluded: they
        describe how the configuration was arrived at, and two searches that reached
        the same point reached the same point. A candidate identity that carried the
        searcher would run the same backtest twice and record it as two trials.

    Example:
        >>> from aqrp.optimization.space import ParameterSpec, SearchSpace
        >>> space = SearchSpace(parameters=(ParameterSpec.integer("n", low=1, high=4, step=1),))
        >>> first = candidate_id(space.resolve({"n": 2}))
        >>> first == candidate_id(space.resolve({"n": 2}))
        True
        >>> first == candidate_id(space.resolve({"n": 3}))
        False
        >>> first.startswith("cd-")
        True
    """
    digest = hash_value({"engine": engine_version, "configuration": configuration.fingerprint()})
    return f"{CANDIDATE_ID_PREFIX}{digest}"


def evaluation_id(
    identifier: str,
    segment: EvaluationSegment,
    *,
    strategy_fingerprint: str = "",
    statistics_config_id: str = "",
    execution_fingerprint: str = "",
    gates_fingerprint: str = "",
    engine_version: str = OPTIMIZATION_ENGINE_VERSION,
) -> str:
    """Return the deterministic identifier of one candidate's evaluation on one segment.

    Args:
        identifier: The candidate's identifier.
        segment: The evaluation segment, whose fingerprint already covers the
            dataset identity, the dataset version, the fold and the purge and
            embargo widths.
        strategy_fingerprint: The strategy the configuration was turned into.
        statistics_config_id: The Module 019 conventions the metrics were measured
            under.
        execution_fingerprint: The Module 013/014/015 configuration the backtest ran
            under - the cost model, the sizer, the risk controls, the fill timing.
        gates_fingerprint: The Module 018 and Module 020 policies in force.
        engine_version: This package's version.

    Returns:
        The fingerprint under the ``ev-`` prefix. This is also the cache key: every
        component of it is one that changes the numbers, and nothing that changes
        the numbers is outside it. In particular the dataset *version* is inside it,
        so a rebuild of a dataset can never be served an evaluation from the build
        before it.
    """
    digest = hash_value(
        {
            "engine": engine_version,
            "candidate": identifier,
            "segment": segment.fingerprint(),
            "strategy": strategy_fingerprint,
            "statistics": statistics_config_id,
            "execution": execution_fingerprint,
            "gates": gates_fingerprint,
        }
    )
    return f"{EVALUATION_ID_PREFIX}{digest}"


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationIdentity:
    """What an optimisation run was, as identifiers a record can be keyed on.

    Attributes:
        result_id: The deterministic identifier of this run, prefixed ``or-``.
        config_id: The specification's own identifier.
        space_id: Which space was searched.
        searcher_id: Which searcher proposed the candidates.
        seed: The seed the searcher was given. Recorded even for a searcher that
            does not use it, so that a reader never has to ask whether a run was
            stochastic.
        strategy_id: The strategy the configurations parameterise.
        strategy_version: Which revision of it.
        strategy_fingerprint: The strategy's own identity digest, when the caller
            supplied one.
        datasets: One ``dataset_id@version`` per distinct dataset the protocol
            names, sorted.
        evaluation_fingerprint: The evaluation protocol's digest - segments, gates
            and access policy.
        objective_ids: The objectives, sorted.
        constraint_ids: The constraints, sorted.
        context_fingerprint: The execution context's digest - the statistics
            conventions and the backtest configuration.
        engine_version: This package's version.

    Example:
        >>> identity = OptimizationIdentity(
        ...     result_id="or-abc", config_id="oc-def", space_id="ss-ghi", searcher_id="grid"
        ... )
        >>> str(identity)
        'or-abc (grid over ss-ghi)'
        >>> identity.is_same_run(identity)
        True
    """

    result_id: str
    config_id: str
    space_id: str
    searcher_id: str
    seed: int = 0
    strategy_id: str = ""
    strategy_version: str = ""
    strategy_fingerprint: str = ""
    datasets: tuple[str, ...] = ()
    evaluation_fingerprint: str = ""
    objective_ids: tuple[str, ...] = ()
    constraint_ids: tuple[str, ...] = ()
    context_fingerprint: str = ""
    engine_version: str = OPTIMIZATION_ENGINE_VERSION

    def is_same_run(self, other: OptimizationIdentity) -> bool:
        """Return whether two identities describe one run.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` when the result identifiers match, which means the same space
            was searched the same way over the same data under the same
            specification.
        """
        return self.result_id == other.result_id

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping."""
        return {
            "result_id": self.result_id,
            "config_id": self.config_id,
            "space_id": self.space_id,
            "searcher_id": self.searcher_id,
            "seed": self.seed,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "strategy_fingerprint": self.strategy_fingerprint,
            "datasets": list(self.datasets),
            "evaluation_fingerprint": self.evaluation_fingerprint,
            "objective_ids": list(self.objective_ids),
            "constraint_ids": list(self.constraint_ids),
            "context_fingerprint": self.context_fingerprint,
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.result_id} ({self.searcher_id} over {self.space_id})"


def derive_identity(
    spec: OptimizationSpec,
    *,
    strategy_id: str = "",
    strategy_version: str = "",
    strategy_fingerprint: str = "",
    context_fingerprint: str = "",
    engine_version: str = OPTIMIZATION_ENGINE_VERSION,
) -> OptimizationIdentity:
    """Derive an optimisation result's identity from what the run was asked to do.

    Args:
        spec: The specification - space, searcher, seed, objectives, constraints,
            evaluation protocol, budget, stopping rules and selection policy.
        strategy_id: The strategy the configurations parameterise.
        strategy_version: Which revision of it.
        strategy_fingerprint: The strategy's own identity digest.
        context_fingerprint: The execution context's digest.
        engine_version: This package's version, overridable so a caller can prove
            the version reaches the identity.

    Returns:
        The identity. No clock is read, and no measured value reaches it - so the
        identifier is known before the first candidate runs, which is what a cache
        and a resumable study both need.
    """
    digest = hash_value(
        {
            "engine": engine_version,
            "spec": spec.fingerprint(),
            "strategy": strategy_fingerprint or f"{strategy_id}@{strategy_version}",
            "context": context_fingerprint,
        }
    )
    return OptimizationIdentity(
        result_id=f"{RESULT_ID_PREFIX}{digest}",
        config_id=spec.config_id,
        space_id=spec.space.space_id,
        searcher_id=spec.searcher_id,
        seed=spec.seed,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        strategy_fingerprint=strategy_fingerprint,
        datasets=tuple(
            f"{dataset}@{version or 'unversioned'}"
            for dataset, version in spec.evaluation.datasets()
        ),
        evaluation_fingerprint=spec.evaluation.fingerprint(),
        objective_ids=tuple(sorted(item.objective_id for item in spec.objectives)),
        constraint_ids=tuple(sorted(item.constraint_id for item in spec.constraints)),
        context_fingerprint=context_fingerprint,
        engine_version=engine_version,
    )
