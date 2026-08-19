"""Typed failures the optimisation engine raises.

Seven kinds, separated because the correct response to each differs and because
one exception type for all seven would make a caller's typo indistinguishable from
a search that was refused for reaching a held-out segment.

**The search space is wrong.** A domain with no values, a range whose upper bound
is below its lower one, a real parameter asked to be enumerated without a step, a
condition naming a parameter nobody declared, a cycle in the conditions.
:class:`SearchSpaceError`, raised where the space is built.

**The request is wrong.** An objective with no direction, a weight supplied for one
objective and not another, a top-K policy with no K, a budget of zero candidates, a
constraint on a metric no objective or evaluation could produce.
:class:`OptimizationConfigError`, raised at construction, because the specification
reaches the result's identity and one that cannot be resolved would produce a
record claiming to have searched under a policy that does not exist.

**The search tried to read a held-out segment.** :class:`HeldOutAccessError`, its
own type because it is the one refusal that is a research error rather than a
programming one, and because a caller catching it wants to say so in a report. It
is raised at specification time - before a single candidate is generated - so the
mistake cannot be discovered after the test segment has already been looked at.

**A candidate could not be evaluated.** :class:`CandidateEvaluationError`, wrapping
whatever went wrong, with the candidate identifier and the stage in the context. By
default the engine converts this into an ``ERROR`` candidate carrying the reason,
because one candidate meeting a shape it did not expect must not suppress the other
four hundred - and the candidates where that happens are frequently the interesting
ones. A caller who would rather stop sets fail-fast on the stopping policy.

**An evaluation ran out of time.** :class:`EvaluationTimeoutError`, raised by an
evaluator that enforces its own limit, recorded as a ``TIMEOUT`` candidate.

**A gate was requested and cannot be run.** :class:`GateUnsatisfiedError` - a
required Module 018 report that is absent, a required Module 020 protocol with no
experiments to run. Raised before the search starts, because a gate that quietly
became optional is the failure the policy exists to prevent.

**A caller asked for something that does not exist.** A searcher identifier nothing
registers, an objective identifier absent from the specification.
:class:`SearcherNotFoundError` - a typo rather than a framework fault, and the
right response is to list what *is* available, which the exception's context does.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "CandidateEvaluationError",
    "EvaluationTimeoutError",
    "GateUnsatisfiedError",
    "HeldOutAccessError",
    "OptimizationConfigError",
    "OptimizationError",
    "SearchSpaceError",
    "SearcherNotFoundError",
]


class OptimizationError(PlatformError):
    """Base class for every failure originating in the optimisation engine."""


class SearchSpaceError(OptimizationError):
    """A search space cannot be turned into a set of configurations.

    An empty domain, inverted bounds, a step that does not divide the range, a
    real parameter with no step asked to enumerate, a condition naming an
    undeclared parameter, a cycle among conditions, two parameters sharing an
    identifier. Raised where the space is built rather than where it is searched,
    because a malformed domain discovered on the four-hundredth candidate has
    wasted the study.
    """


class OptimizationConfigError(OptimizationError):
    """The optimisation specification cannot be turned into a run.

    An objective naming a segment the evaluation does not declare, a weighted
    policy with a missing weight, a lexicographic policy with duplicate
    priorities, ``TOP_K`` without a K, a budget bound that is not positive, a
    Pareto policy with one objective. Raised at construction, because the
    specification is part of the result's identity: one that cannot be resolved is
    a run that would claim to have optimised something nobody stated.
    """


class HeldOutAccessError(OptimizationConfigError):
    """The search was asked to select against a segment declared held out.

    An objective, a constraint or an early-stopping threshold naming a segment
    whose role is ``TEST`` while the test-access policy forbids it. Raised when the
    specification is built, before any candidate exists, because the whole value of
    a held-out segment is that nothing was chosen against it - and a refusal that
    arrived after the search had already read it would come too late to restore
    that.
    """


class GateUnsatisfiedError(OptimizationError):
    """A gate the caller required cannot be run, or was not satisfied.

    A ``REQUIRED`` Module 018 validation policy over a segment carrying no report,
    or carrying one whose blocking findings stand; a ``REQUIRED`` Module 020
    robustness policy with no experiments and no analyser to run them. Raised
    before the first candidate: a run that skipped a required gate and reported its
    candidates anyway is a run whose table cannot be distinguished from one that
    passed.
    """


class CandidateEvaluationError(OptimizationError):
    """A candidate's evaluation raised.

    Carries the candidate identifier, the stage and the original exception.
    Evaluators are not trusted to be total. By default the engine converts this
    into an ``ERROR`` candidate carrying the reason, so that one candidate meeting
    an unexpected shape does not suppress the rest - but the type exists so that a
    caller who would rather stop than under-report can ask for fail-fast.
    """


class EvaluationTimeoutError(CandidateEvaluationError):
    """An evaluator reported that it exceeded the time it was given.

    Distinct from :class:`CandidateEvaluationError` because a timeout says nothing
    about the candidate - re-running it with more time may well succeed - whereas a
    raised evaluation usually says something about the configuration.
    """


class SearcherNotFoundError(OptimizationError):
    """A caller named a searcher, an objective or a candidate that does not exist.

    Distinct from :class:`OptimizationConfigError` because this is a typo rather
    than a malformed study, and because the right response is to list what *is*
    registered - which the exception's context does.
    """
