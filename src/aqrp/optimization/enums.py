"""The closed vocabularies an optimisation run is described with.

Twelve enumerations, kept on separate axes deliberately. A search is described by
what it varied, what it was asked to improve, what it had to respect, how much it
was allowed to spend, what happened to each candidate and how the winner - if a
winner was asked for at all - was chosen. Collapsing any two of those into one
type would make a run that failed indistinguishable from one that was refused, or
a candidate that broke a constraint indistinguishable from one that crashed.

Three absences are as deliberate as the members.

**There is no ``BETTER``, no ``WORSE`` and no ``SCORE``.** A direction belongs to
an objective the caller declared, never to a metric and never to a candidate. Two
candidates are comparable only through
:class:`~aqrp.optimization.objectives.ObjectiveSpec` values whose direction
somebody wrote down.

**There is no ``AUTO`` anywhere.** Not for the direction, not for the selection
policy, not for the gates. A default that chose one of these would be the module
choosing what the search was *for*, which is exactly the decision that has to stay
with the caller and in the record.

**There is no ``PASSED``.** A candidate is ``FEASIBLE`` against constraints
somebody stated, and feasibility is not a verdict about a strategy.
"""

from __future__ import annotations

import enum

__all__ = [
    "CandidateStatus",
    "ConditionOperator",
    "ConstraintOperator",
    "ErrorClass",
    "EvaluationSource",
    "FailureStage",
    "GatePolicy",
    "HeldOutAccess",
    "ObjectiveDirection",
    "ObjectiveStatus",
    "ParameterKind",
    "SearchFamily",
    "SelectionKind",
    "TerminationReason",
]


class ParameterKind(enum.StrEnum):
    """What kind of value a search-space parameter holds.

    Five kinds rather than arbitrary Python types, for the reason Module 012 gives
    four: a domain that could express anything could not be enumerated, sampled,
    rendered in a table or read back from JSON.
    """

    INTEGER = "integer"
    """A whole number over an inclusive range with an explicit step."""

    REAL = "real"
    """A finite real number over an inclusive range. Enumerable only when a step
    is declared - a grid over a continuum is not a grid."""

    CATEGORICAL = "categorical"
    """One of a stated set of names."""

    BOOLEAN = "boolean"
    """A switch. Its domain is exactly ``(False, True)`` and nothing else."""

    DISCRETE = "discrete"
    """One of a stated set of numbers, which need not be evenly spaced. What a
    caller reaches for when the candidate periods are 5, 8, 13 and 21."""


class ConditionOperator(enum.StrEnum):
    """How a conditional parameter's activation is decided.

    A condition reads another parameter's *assigned value* and nothing else. It
    cannot read a metric, a result or a candidate's outcome, which is what keeps a
    conditional search space a declaration rather than a feedback loop.
    """

    EQUALS = "equals"
    """Active when the named parameter took exactly this value."""

    NOT_EQUALS = "not_equals"
    """Active when the named parameter took anything else."""

    IN = "in"
    """Active when the named parameter took one of these values."""

    NOT_IN = "not_in"
    """Active when the named parameter took none of these values."""


class ObjectiveDirection(enum.StrEnum):
    """Which way an objective is better.

    Always declared, never inferred. Module 019 records a ``direction`` on a metric
    specification as *renderer metadata*, and reading it here would mean a caller
    who wanted to minimise turnover in one study and maximise it in another could
    not say so - and, worse, that a metric whose better direction depends on the
    question would acquire one silently.
    """

    MAXIMIZE = "maximize"
    """Larger is better, for this objective, in this study."""

    MINIMIZE = "minimize"
    """Smaller is better, for this objective, in this study."""


class ObjectiveStatus(enum.StrEnum):
    """What happened when an objective was read off a candidate's measurement."""

    DEFINED = "defined"
    """The metric was measured and holds a finite value."""

    UNDEFINED = "undefined"
    """The metric ran and has no value - a Sharpe ratio over zero volatility, a
    profit factor over no losing trade. Not zero, and never treated as one."""

    NOT_MEASURED = "not_measured"
    """The metric was not computed at all: not selected, or not applicable to the
    run. Distinct from :attr:`UNDEFINED`, because "nobody asked" and "asked, and
    there is no answer" are different facts about a candidate."""

    NOT_EVALUATED = "not_evaluated"
    """The candidate never reached the objective stage - it failed earlier, or it
    was refused before it ran."""


class ConstraintOperator(enum.StrEnum):
    """How a constraint compares a measured value with its threshold."""

    AT_LEAST = "at_least"
    """The value must be greater than or equal to the threshold."""

    AT_MOST = "at_most"
    """The value must be less than or equal to the threshold."""

    GREATER_THAN = "greater_than"
    """The value must be strictly greater than the threshold."""

    LESS_THAN = "less_than"
    """The value must be strictly less than the threshold."""

    EQUAL_TO = "equal_to"
    """The value must equal the threshold, within the declared tolerance."""

    NOT_EQUAL_TO = "not_equal_to"
    """The value must differ from the threshold by more than the tolerance."""


class CandidateStatus(enum.StrEnum):
    """What became of one candidate.

    Six statuses, and only one of them means "evaluated, and every declared
    constraint holds". None of them is discarded: a run that reported its
    successes and dropped everything else would report a search that never
    happened.
    """

    SUCCESS = "success"
    """Evaluated end to end, and every declared constraint holds."""

    INFEASIBLE = "infeasible"
    """Evaluated end to end, and at least one declared constraint does not hold. A
    complete, usable measurement - it simply may not be selected."""

    INVALID = "invalid"
    """The candidate could not be turned into a run: a configuration the strategy
    factory refused, a parameter combination the space permits and the rule does
    not, a segment whose validation gate is unmet."""

    ERROR = "error"
    """Something raised while the candidate was being evaluated. Recorded with its
    stage and classification, never swallowed."""

    TIMEOUT = "timeout"
    """The evaluator reported that it exceeded the time it was given."""

    SKIPPED = "skipped"
    """The candidate was not evaluated, and the reason is recorded: a duplicate of
    one already generated, or a budget that ran out before it was reached."""


class FailureStage(enum.StrEnum):
    """Where in the pipeline a candidate stopped.

    The stage is recorded because "the backtest raised" and "the objective metric
    was never computed" call for opposite responses, and a single ``failed`` flag
    makes them the same row.
    """

    GENERATION = "generation"
    """While the searcher was producing the candidate."""

    RESOLUTION = "resolution"
    """While the assignment was being resolved against the search space."""

    STRATEGY = "strategy"
    """While the configuration was being turned into a strategy."""

    BACKTEST = "backtest"
    """Inside Module 013."""

    STATISTICS = "statistics"
    """Inside Module 019."""

    VALIDATION = "validation"
    """At the Module 018 gate."""

    ROBUSTNESS = "robustness"
    """Inside Module 020."""

    OBJECTIVE = "objective"
    """While objectives were being read off the measurement."""

    CONSTRAINT = "constraint"
    """While constraints were being evaluated."""


class ErrorClass(enum.StrEnum):
    """What kind of failure a candidate met.

    Coarse deliberately. A finer taxonomy would be a guess about somebody else's
    exception hierarchy; these six are the distinctions that change what a caller
    does next.
    """

    SPECIFICATION = "specification"
    """The request was malformed - a configuration the rule rejects, a metric that
    does not exist. Re-running will not help."""

    DATA = "data"
    """The data could not support the evaluation."""

    EVALUATION = "evaluation"
    """The evaluation itself raised."""

    RESOURCE = "resource"
    """Memory, disk or a process limit."""

    TIMEOUT = "timeout"
    """The evaluation exceeded the time it was given."""

    UNKNOWN = "unknown"
    """An exception this module cannot classify. Recorded as unknown rather than
    assigned to the nearest plausible class."""


class GatePolicy(enum.StrEnum):
    """How strictly a declared gate is applied.

    Used for the Module 018 data-validation gate and the Module 020 robustness
    gate. There is no fourth member meaning "apply it if it happens to be
    configured": a gate that silently becomes optional is not a gate.
    """

    REQUIRED = "required"
    """The gate must run and must be satisfied. A run that cannot run it is refused
    before the first candidate, rather than reported as one that passed."""

    OPTIONAL = "optional"
    """The gate runs where the inputs for it exist, and its outcome is recorded
    beside every candidate without deciding anything."""

    DISABLED = "disabled"
    """The gate does not run, and every result says so."""


class HeldOutAccess(enum.StrEnum):
    """What the search may do with a segment declared held out.

    This is the anti-overfitting control that is *structural* rather than advisory:
    an objective or a constraint naming a held-out segment is refused when the
    policy forbids it, at specification time, before a single candidate exists.
    """

    FORBIDDEN = "forbidden"
    """The search may not read the segment at all. The default, because a test
    segment consulted during selection is a validation segment whatever it is
    called."""

    REPORT_ONLY = "report_only"
    """The segment may be measured and reported, and may not appear in any
    objective, constraint, threshold or selection. Every such measurement is marked
    held out in the result."""

    ALLOWED = "allowed"
    """The search may select against the segment. Never a default and never
    implied: a caller writes this down, and the result carries it so that any
    reader knows the reported figure is an in-sample one."""


class SelectionKind(enum.StrEnum):
    """How the winner - or the shortlist, or nothing - is chosen.

    A selection policy is a declaration about what the caller intends to do with
    the run, and it is separate from the objectives because the same objectives
    support several. There is no default that picks a winner: a caller who states
    no policy gets :attr:`RETURN_ALL_FEASIBLE`.
    """

    RETURN_ALL_FEASIBLE = "return_all_feasible"
    """Every feasible candidate, in generation order, and no winner. What a run
    with no stated policy produces."""

    BEST_FEASIBLE = "best_feasible"
    """The single best feasible candidate under exactly one objective."""

    TOP_K = "top_k"
    """The best K feasible candidates under exactly one objective, with an explicit
    K and deterministic tie-breaking."""

    PARETO_FRONTIER = "pareto_frontier"
    """Every feasible candidate no other feasible candidate dominates, under two or
    more objectives. Nothing is dropped and nothing is weighted."""

    LEXICOGRAPHIC = "lexicographic"
    """Ordered by the first objective, ties broken by the second, and so on, under
    priorities the caller supplied."""

    WEIGHTED_OBJECTIVE = "weighted_objective"
    """Ordered by a weighted sum of direction-signed objective values, under
    weights the caller supplied. The expression is recorded in full."""


class SearchFamily(enum.StrEnum):
    """What kind of search a searcher performs.

    A family rather than a fixed list of methods: a searcher declares which of
    these it belongs to, so a method added later describes itself without this
    enumeration - or the engine - being edited. Two of the five are implemented in
    this module; the rest are named so that the protocol they must satisfy is
    settled before anybody writes one.
    """

    ENUMERATIVE = "enumerative"
    """Visits exactly the configurations the domain contains. Grid search."""

    STOCHASTIC = "stochastic"
    """Draws from the domain under a recorded seed. Random search."""

    ADAPTIVE = "adaptive"
    """Chooses the next candidate from the results of earlier ones. Bayesian
    optimisation and its relatives. **Not implemented here** - a surrogate model is
    a model, and models belong to Module 024."""

    POPULATION = "population"
    """Maintains a population and derives the next generation from it. Evolutionary
    and swarm methods. Not implemented here."""

    MULTI_FIDELITY = "multi_fidelity"
    """Spends unequal budget on candidates - successive halving, Hyperband. Not
    implemented here."""


class EvaluationSource(enum.StrEnum):
    """Where a candidate's measurement came from."""

    COMPUTED = "computed"
    """The pipeline ran for this candidate."""

    CACHE = "cache"
    """An identical evaluation - same strategy, parameters, dataset version, gates,
    execution and statistics configuration, same engine version - was already in
    the cache the caller supplied."""


class TerminationReason(enum.StrEnum):
    """Why the run stopped.

    Always recorded, including when nothing unusual happened, because "the search
    finished" and "the search ran out of budget" produce identical candidate tables
    and opposite conclusions.
    """

    SEARCH_EXHAUSTED = "search_exhausted"
    """The searcher had nothing left to propose. The only reason under which a
    grid's coverage of its domain is complete."""

    MAX_CANDIDATES = "max_candidates"
    """The candidate budget was reached."""

    MAX_EVALUATIONS = "max_evaluations"
    """The evaluation budget was reached."""

    MAX_FAILURES = "max_failures"
    """The failure budget was reached."""

    WALL_CLOCK = "wall_clock"
    """The time budget was reached, checked between candidates."""

    OBJECTIVE_THRESHOLD = "objective_threshold"
    """An explicitly configured early-stopping threshold was met."""

    CONSECUTIVE_INFEASIBLE = "consecutive_infeasible"
    """An explicitly configured run of infeasible candidates was reached."""

    FIRST_FEASIBLE = "first_feasible"
    """The caller asked to stop at the first feasible candidate."""

    FAIL_FAST = "fail_fast"
    """A candidate failed and the configured policy is to stop rather than record
    and continue."""
