"""The boundary, enforced by a machine rather than promised by a docstring.

Module 023 orchestrates research; it does not discover research. Every other file in
this package is written to honour that. This one checks it, at three moments, and
raises :class:`~aqrp.research.errors.HiddenSearchError` when it does not hold.

**At plan time.** :func:`check_plan` refuses a plan that asks this layer to do
something it must not: a stage whose operation names a search capability, a
configuration section carrying a parameter *range* rather than a parameter *value*,
an optimisation section reached through a stage that is not an explicitly declared
``OPTIMIZATION`` stage, or a plan whose branches were meant to be derived rather than
supplied.

**At dispatch time.** :func:`check_optimization_stage` refuses to hand work to
Module 021 unless the plan declared both the optimisation section and the
optimisation stage. It is called by the adapter, not by the plan checker, because
the two must be independently true: a plan can be edited after it was validated, and
the call into the optimiser is the last place the question can still be asked.

**At import time, on demand.** :func:`verify_no_search_surface` walks this package's
own public names and refuses any callable whose name claims a forbidden capability.
It is what makes the guarantee testable rather than aspirational: `aqrp research
verify` runs it, and it fails if somebody adds ``select_best_stage`` to this package
in two years' time. A guard that has never been observed to fail is not known to be a
guard, so it is written to be run.

**What is forbidden, and why each one.**

*Strategy generation and mutation.* A strategy is declared, not discovered
(ADR-0023). The orchestrator runs the strategies a plan names.

*Parameter generation.* Expanding ``fast in 5..50 step 5`` into ten values is a
search over a space, which is Module 021's job precisely because Module 021 records
every candidate it proposed - including the duplicates, the infeasible ones and the
failures - and that count is the input to every multiple-testing correction the
layers above apply. Ten parameter sets this layer expanded would produce ten results
and no honest trial count anywhere.

*Ranking, scoring and selecting a maximum or minimum.* Aggregation reports; it does
not order. If Module 021 returns a selection, it is preserved exactly as an external
result, attributed to the module that made it.

*Machine learning, Bayesian optimisation, evolutionary search, reinforcement
learning.* Each is a way of proposing the next thing to try from what the last thing
returned. All four belong above or beside this layer, never inside it, and `ml` is
forbidden to this package by the architecture contract as well as by this list.

*Automatically altering a plan to improve a result.* The one that would be hardest
to detect afterwards, because the artefact of a plan that edited itself is
indistinguishable from the artefact of a plan somebody wrote. A plan is immutable;
:meth:`~aqrp.research.plan.ResearchPlan.revise` produces a new version that names the
one it supersedes, and nothing in this package calls it.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.research.enums import StageKind
from aqrp.research.errors import HiddenSearchError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from aqrp.research.plan import ResearchPlan
    from aqrp.research.step import ResearchStep

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "RANGE_KEYS",
    "SEARCH_MODULE",
    "check_optimization_stage",
    "check_plan",
    "check_selection_is_external",
    "sequence_is_plan_order",
    "verify_no_search_surface",
]

#: The module that is allowed to search, and the only one this layer may hand a
#: search to. Named as a constant so that the refusal message can point somewhere.
SEARCH_MODULE: Final[str] = "aqrp.optimization (Module 021)"

#: Every capability this module refuses to perform, as the operator sees them. The
#: list is the machine-readable form of §14 of the module's contract; each entry is
#: quoted back in the error when a plan asks for it.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "generating a strategy",
    "mutating a strategy",
    "generating or widening a parameter set",
    "building a parameter grid",
    "ranking results",
    "scoring results",
    "selecting a best, maximum or minimum result",
    "fitting a model",
    "Bayesian or surrogate-model search",
    "evolutionary or genetic search",
    "reinforcement learning",
    "deciding a profitability threshold",
    "altering a research plan to improve a result",
)

#: Name fragments that claim a forbidden capability. Checked against this package's
#: own public callables by :func:`verify_no_search_surface`, and against a plan's
#: declared operations by :func:`check_plan`.
#:
#: Deliberately blunt. A fragment list produces false positives - a function honestly
#: called ``describe_ranking_of_external_result`` would trip it - and that is the
#: right trade: the cost of a false positive is renaming a function, and the cost of
#: a false negative is a search nobody recorded.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "argmax",
    "argmin",
    "bayesian",
    "best_",
    "_best",
    "crossover",
    "evolve",
    "generate_candidate",
    "generate_parameter",
    "generate_strategy",
    "grid_search",
    "mutate",
    "optimise_",
    "optimize_",
    "pick_best",
    "propose_candidate",
    "rank_",
    "_rank",
    "reinforce",
    "score_",
    "select_best",
    "surrogate",
    "tournament",
    "tune_",
)

#: Configuration keys that describe a *space* rather than a *value*. A plan section
#: carrying one of these outside an ``optimization`` section is asking this layer to
#: expand it, which is generating parameters.
#:
#: ``low``/``high``/``step``/``choices``/``distribution`` are the vocabulary Module
#: 021's :class:`~aqrp.optimization.space.ParameterSpec` uses, so a caller who copied
#: a search space into the ``parameters`` section is caught by name.
RANGE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "choices",
        "distribution",
        "grid",
        "high",
        "low",
        "range",
        "search_space",
        "space",
        "step",
        "values",
    }
)


def check_plan(plan: ResearchPlan) -> None:
    """Refuse a plan that asks the orchestrator to perform research.

    Args:
        plan: The plan.

    Raises:
        HiddenSearchError: If a stage's operation name claims a forbidden
            capability, if the ``parameters`` or ``strategy`` section describes a
            space rather than values, if an optimisation section exists without an
            optimisation stage to consume it, or if a stage other than an
            ``OPTIMIZATION`` stage names an operation in the optimisation namespace.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     configuration={"strategy": {"id": "sma"}, "parameters": {"fast": 20}},
        ...     steps=(
        ...         ResearchStep(
        ...             name="resolve",
        ...             stage=StageSpec(kind=StageKind.STRATEGY, operation="strategy.resolve"),
        ...         ),
        ...     ),
        ... )
        >>> check_plan(plan)
    """
    for step in plan.steps:
        _check_operation(step)
    _check_no_spaces(plan)
    _check_optimization_declaration(plan)


def _check_operation(step: ResearchStep) -> None:
    """Refuse a step whose operation claims a forbidden capability.

    Args:
        step: The step.

    Raises:
        HiddenSearchError: If the operation's name contains a forbidden fragment, or
            if a non-optimisation stage dispatches into the optimisation namespace.
    """
    operation = step.stage.operation.lower()
    for fragment in FORBIDDEN_NAME_FRAGMENTS:
        if fragment in operation:
            message = (
                "a stage operation names a capability this module does not perform; "
                f"searching, ranking and selecting belong to {SEARCH_MODULE}"
            )
            raise HiddenSearchError(
                message,
                context={
                    "step": step.name,
                    "operation": step.stage.operation,
                    "fragment": fragment,
                    "forbidden": list(FORBIDDEN_CAPABILITIES),
                },
            )
    if operation.startswith("optimization.") and not step.stage.kind.is_search:
        message = (
            "only an explicitly declared OPTIMIZATION stage may reach Module 021; "
            "a stage of another kind that dispatches into it is a search with no "
            "declaration behind it"
        )
        raise HiddenSearchError(
            message,
            context={
                "step": step.name,
                "kind": step.stage.kind.value,
                "operation": step.stage.operation,
            },
        )


def _check_no_spaces(plan: ResearchPlan) -> None:
    """Refuse a plan whose parameters describe a space rather than values.

    Args:
        plan: The plan.

    Raises:
        HiddenSearchError: If the ``parameters`` or ``strategy`` section carries a
            key from :data:`RANGE_KEYS`.
    """
    for section in ("parameters", "strategy"):
        payload = plan.configuration.get(section)
        if not isinstance(payload, dict):
            continue
        offending = sorted(_range_keys_in(payload))
        if offending:
            message = (
                f"the {section!r} section describes a space rather than values; "
                f"expanding it would be generating parameters, which belongs to "
                f"{SEARCH_MODULE} because that is where every candidate tried is "
                "recorded"
            )
            raise HiddenSearchError(
                message,
                context={
                    "section": section,
                    "keys": offending,
                    "remedy": (
                        "declare fixed values here, and put the space in the "
                        "'optimization' section of an OPTIMIZATION stage"
                    ),
                },
            )


def _range_keys_in(payload: Mapping[str, Any], *, depth: int = 0) -> set[str]:
    """Return the range-describing keys anywhere in a configuration payload.

    Args:
        payload: The section.
        depth: The current nesting depth, bounded so that a deeply nested payload
            cannot make the check expensive.

    Returns:
        The offending keys, with their paths.
    """
    max_depth = 6
    found: set[str] = set()
    if depth > max_depth:
        return found
    for key, value in payload.items():
        if key.lower() in RANGE_KEYS:
            found.add(key)
        if isinstance(value, dict):
            found.update(f"{key}.{item}" for item in _range_keys_in(value, depth=depth + 1))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, dict):
                    found.update(
                        f"{key}[].{nested}" for nested in _range_keys_in(item, depth=depth + 1)
                    )
    return found


def _check_optimization_declaration(plan: ResearchPlan) -> None:
    """Refuse a plan whose optimisation is implicit in either direction.

    Args:
        plan: The plan.

    Raises:
        HiddenSearchError: If the plan declares an optimisation stage with no
            optimisation section, or an optimisation section with no stage.
    """
    stages = plan.steps_of_kind(StageKind.OPTIMIZATION)
    section = plan.configuration.get("optimization")
    if stages and not section:
        message = (
            "an optimisation stage was declared with no optimisation configuration; "
            "this module never constructs a search space, a searcher, an objective "
            "or a budget for Module 021"
        )
        raise HiddenSearchError(message, context={"steps": [step.name for step in stages]})
    if section and not stages:
        message = (
            "an optimisation configuration was declared with no stage to consume it; "
            "Module 021 is never invoked implicitly"
        )
        raise HiddenSearchError(message, context={"section": "optimization"})


def check_optimization_stage(plan: ResearchPlan, step: ResearchStep) -> Mapping[str, Any]:
    """Refuse a call into Module 021 that the plan did not explicitly ask for.

    Called by the optimisation adapter immediately before it builds a request, so
    that the question is asked at the last moment it can still be asked - a plan can
    be validated and then edited, and this is the check that a dispatch cannot go
    around.

    Args:
        plan: The plan being executed.
        step: The step about to dispatch.

    Returns:
        The plan's declared optimisation configuration, which the adapter passes
        through unchanged.

    Raises:
        HiddenSearchError: If the step is not an ``OPTIMIZATION`` stage, or if the
            plan declares no optimisation configuration.
    """
    if not step.stage.kind.is_search:
        message = f"only an explicitly declared OPTIMIZATION stage may reach {SEARCH_MODULE}"
        raise HiddenSearchError(message, context={"step": step.name, "kind": step.stage.kind.value})
    section = plan.configuration.get("optimization")
    if not isinstance(section, dict) or not section:
        message = (
            "the plan declares no optimisation configuration; this module constructs "
            "no search space, no searcher, no objective and no optimisation budget"
        )
        raise HiddenSearchError(message, context={"step": step.name})
    return dict(section)


def check_selection_is_external(source_module: str, selection: Any) -> Any:
    """Return a selection unchanged, having recorded where it came from.

    The one path by which a "best candidate" reaches a research result. Module 021
    may return a selection, because it was asked for one and because it recorded
    every candidate it tried alongside it. This function's whole job is to refuse a
    selection that claims to come from anywhere else, so that a result carrying one
    always attributes it.

    Args:
        source_module: Which module produced the selection.
        selection: Whatever it produced. Passed through untouched: this module never
            re-orders, re-scores, filters or re-interprets it.

    Returns:
        The selection, exactly as given.

    Raises:
        HiddenSearchError: If the selection did not come from Module 021.

    Example:
        >>> check_selection_is_external("aqrp.optimization", {"candidate": "c-1"})
        {'candidate': 'c-1'}
    """
    if selection is None:
        return None
    if not source_module.startswith("aqrp.optimization"):
        message = (
            "a selection reached the research result from somewhere other than "
            f"{SEARCH_MODULE}; this module ranks nothing and selects nothing"
        )
        raise HiddenSearchError(
            message, context={"source": source_module, "forbidden": list(FORBIDDEN_CAPABILITIES)}
        )
    return selection


def verify_no_search_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a callable that claims to search.

    Walks :mod:`aqrp.research`'s public surface and checks every exported name - and
    every public method on every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which is
            what a caller wants; supplied explicitly by a test proving the check can
            fail.

    Returns:
        Every name inspected, in sorted order, so that a caller can assert the check
        actually looked at something. A guard that silently inspected nothing would
        pass forever.

    Raises:
        HiddenSearchError: If any inspected name claims a forbidden capability.

    Example:
        >>> inspected = verify_no_search_surface()
        >>> len(inspected) > 40
        True
        >>> verify_no_search_surface(["select_best_candidate"])
        Traceback (most recent call last):
        ...
        aqrp.research.errors.HiddenSearchError: this package exports a name that claims...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exports a name that claims a capability Module 023 "
                    f"does not have; searching, ranking and selecting belong to "
                    f"{SEARCH_MODULE}"
                )
                raise HiddenSearchError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, methods included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its
        public methods too, because a forbidden capability is at least as likely to
        arrive as ``ResearchResult.rank_stages`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is self-inspection
    # - the package reading its own public surface - and not a dependency: a static
    # `import aqrp.research` here would make `guard` depend on the package `__init__`
    # that imports `guard`, which is a real cycle rather than an apparent one.
    package = importlib.import_module("aqrp.research")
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


def sequence_is_plan_order(declared: Sequence[str], observed: Sequence[str]) -> bool:
    """Return whether an observed ordering is the plan's own.

    A small helper with one job: let a caller - or a test - assert that a sequence of
    stage results is in the graph's canonical order rather than in an order somebody
    chose. Aggregation must not reorder, and this is how "must not" is checked.

    Args:
        declared: The canonical order, from
            :attr:`~aqrp.research.graph.StageGraph.order`.
        observed: The order the results are actually in.

    Returns:
        Whether the two agree exactly.

    Example:
        >>> sequence_is_plan_order(("a", "b"), ("a", "b"))
        True
        >>> sequence_is_plan_order(("a", "b"), ("b", "a"))
        False
    """
    return tuple(declared) == tuple(observed)
