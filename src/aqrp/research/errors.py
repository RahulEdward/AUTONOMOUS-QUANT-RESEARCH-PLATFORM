"""Typed failures the orchestration layer raises.

Ten kinds, separated because the correct response to each differs and because one
exception type for all ten would make a caller's typo indistinguishable from a
corrupted checkpoint - and, worse, would make a refusal to search indistinguishable
from an ordinary configuration mistake.

**The plan is not a plan.** A stage naming a dependency that does not exist, two
stages sharing an identifier, a cycle, a stage of a kind whose configuration
section the plan never declared, an output nothing produces.
:class:`ResearchPlanError`, raised where the plan is built or validated, because
every identifier downstream is derived from it and a plan that cannot be resolved
would produce a run claiming to execute a study that does not exist.

**The graph cannot be ordered.** :class:`DependencyError`, carrying the offending
path or name. Split out from the plan error because the remedy differs: a cycle is
fixed by removing an edge, and a missing declaration is fixed by adding one.

**A transition is not permitted.** :class:`StateTransitionError`, carrying the
state the run or stage is in, the state that was asked for, and the transitions
that *are* available. Raised rather than logged: a failed stage that was allowed to
become completed is the one corruption nothing downstream can detect.

**A budget ran out.** :class:`BudgetExhaustedError`, carrying the dimension and the
limit. Raised only where a caller asked to be stopped; the orchestrator's own path
*records* exhaustion and preserves what completed, because a run that raised on its
last stage would throw away everything before it.

**A stage broke.** :class:`StageExecutionError`, wrapping whatever the handler
raised. It never escapes the orchestrator on the ordinary path - it becomes a
``FAILED`` stage with the reason recorded - and exists so that a handler failure
carries the stage identity that the underlying exception does not.

**A handler is missing or unusable.** :class:`StageHandlerError`. Distinct from a
stage that broke: an unregistered operation is a wiring mistake found before
anything runs, and a handler that returned the wrong shape is a contract breach.

**The checkpoint cannot be trusted.** :class:`CheckpointError` for a store that
could not read or write, and :class:`CheckpointIncompatibleError` for one whose
digest, plan fingerprint or module versions do not match the run being resumed.
The second is the important one: resuming onto a changed plan silently produces a
result that no single plan ever specified.

**Reproduction is not possible.** :class:`ReproducibilityUnavailableError`, raised
only when a caller asked for strict reproduction and an input artefact or an
environment is gone. The default is to *report* ``PARTIAL`` or ``UNKNOWN``, because
a study that cannot be reproduced is a fact about the study rather than an error in
the code reading it.

**The orchestrator was asked to do research.** :class:`HiddenSearchError`. Its own
type, at the top of nothing and catchable on its own, because it is the module's
central promise being enforced rather than a programming mistake: a plan that asked
this layer to generate a strategy, build a parameter grid, rank results, choose a
maximum or reach Module 021 without declaring it is refused here, by name, with the
capability it asked for in the context.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "BudgetExhaustedError",
    "CheckpointError",
    "CheckpointIncompatibleError",
    "DependencyError",
    "HiddenSearchError",
    "ReproducibilityUnavailableError",
    "ResearchError",
    "ResearchPlanError",
    "StageExecutionError",
    "StageHandlerError",
    "StateTransitionError",
]


class ResearchError(PlatformError):
    """Base class for every failure originating in the orchestration layer."""


class ResearchPlanError(ResearchError):
    """A plan cannot be turned into a runnable graph.

    A blank objective, a duplicate step identifier, a stage whose kind requires a
    configuration section the plan never declared, an artefact requirement nothing
    produces, a budget with a negative limit, a parallel policy with no width.
    Raised where the plan is built or validated rather than where a stage runs,
    because a malformed plan discovered halfway through has already spent budget.
    """


class DependencyError(ResearchError):
    """The dependency graph cannot be ordered.

    A dependency naming a step that does not exist, a step depending on itself, a
    cycle - the offending path is in the context - or a stage reading an output no
    upstream stage declares. Refused before execution: a graph that could not be
    ordered would be ordered by whatever the scheduler happened to visit first,
    which is exactly the non-determinism this module exists to prevent.
    """


class StateTransitionError(ResearchError):
    """A run or a stage was asked to move somewhere the table does not permit.

    Carries the current state, the requested state and the permitted set. Both
    tables are small and total: every state names exactly what it may become, the
    terminal states name nothing, and ``COMPLETED`` is reachable only from
    ``RUNNING``.
    """


class BudgetExhaustedError(ResearchError):
    """A declared budget dimension was reached and the caller asked to be stopped.

    Carries the dimension, the limit and the observed value. The orchestrator's own
    scheduling path does not raise this: it records the exhaustion, stops launching
    new work, finishes what is running according to the plan's policy and returns a
    partial result. This exists for callers who drive a budget ledger directly.
    """


class StageExecutionError(ResearchError):
    """A stage handler raised.

    Carries the step identifier, the stage kind and the underlying error's type and
    message. On the ordinary path the orchestrator catches this and turns it into a
    ``FAILED`` stage with the reason recorded, so it reaches a caller only from
    :meth:`~aqrp.research.orchestrator.ResearchOrchestrator.run_stage`, which
    executes exactly one stage and has nowhere to record it.
    """


class StageHandlerError(ResearchError):
    """A stage cannot be dispatched, or its handler did not honour the contract.

    An operation with no registered handler, a handler registered twice under one
    name, or a handler that returned something other than a
    :class:`~aqrp.research.stage.StageOutcome`. A wiring mistake rather than a
    research failure, and separated from :class:`StageExecutionError` so that a run
    which failed because a handler was missing is never mistaken for one whose
    backtest broke.
    """


class CheckpointError(ResearchError):
    """A checkpoint could not be written or read.

    An unwritable directory, an unreadable file, a document that is not canonical
    JSON. An operational problem: distinct from
    :class:`CheckpointIncompatibleError`, which is a research problem.
    """


class CheckpointIncompatibleError(CheckpointError):
    """A checkpoint cannot be resumed onto this plan or this build.

    Raised when the stored digest does not match the stored content, when the plan
    fingerprint differs from the plan being resumed, when the recorded module
    versions differ from the running ones, or when the schema version is one this
    build does not know. Refusal is the only safe answer: a run resumed onto an
    edited plan produces a result that no single plan ever specified, and nothing
    in the artefact would say so.
    """


class ReproducibilityUnavailableError(ResearchError):
    """Exact reproduction was demanded and cannot be provided.

    An input artefact that is no longer in the archive, an environment that was
    never recorded, a plan that declared no seed while its stages used randomness.
    Raised only under ``strict=True``; the default path returns an assessment at
    level ``PARTIAL`` or ``UNKNOWN``, because reporting that a study cannot be
    reproduced is more useful than refusing to describe it.
    """


class HiddenSearchError(ResearchError):
    """The orchestrator was asked to perform research rather than orchestrate it.

    Raised when a plan or a caller asks this layer to generate a strategy, generate
    or widen a parameter set, mutate a candidate, rank or score results, select a
    maximum or a minimum, fit a model, or reach Module 021 through a stage that is
    not an explicitly declared ``OPTIMIZATION`` stage. Also raised by
    :func:`~aqrp.research.guard.verify_no_search_surface` when this package itself
    has grown a callable whose name claims one of those capabilities.

    Its own type, and never folded into :class:`ResearchPlanError`, because the two
    call for different responses. A malformed plan is corrected; a plan that wanted
    a search is *moved*, to Module 021, which does searching and records every
    candidate it tried. The capability that was asked for is in the context so that
    the message can say which.
    """
