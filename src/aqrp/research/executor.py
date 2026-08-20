"""Running independent stages at once, without letting the schedule decide anything.

Stages within one wave of :meth:`~aqrp.research.graph.StageGraph.waves` are
independent by construction: none of them depends on another, so none can see
another's output. They can therefore run concurrently, and the only thing that
matters is that concurrency changes *when* work happens and nothing else.

**Four properties hold whatever the width.**

*The stages are the same*, because the graph is derived from the plan and never from
a result. *Their identities are the same*, because a stage identity covers the run,
the step, the attempt and the upstream outputs consumed - not the thread, not the
order, not the clock. *The recorded order is the same*, because results are
reassembled in the graph's canonical order rather than in completion order. And *the
outcome is the same*, because nothing anywhere in this package compares two stages
with each other.

**The executor returns results in the order it was given work.** That is the whole
contract, and it is Module 021's contract too: this module reuses
:class:`~aqrp.optimization.parallel.EvaluationExecutor` rather than writing a second
one. Duplicating it would mean two implementations of "in-order, bounded, exceptions
travel with their item" that could drift apart, and the property they both exist to
guarantee is exactly the kind that drifts silently.

**Exceptions travel with their item.** An executor never swallows one and never lets
one failed stage cancel a wave. The orchestrator turns each into a ``FAILED`` stage
with the reason recorded and then applies the plan's failure policy - which is the
behaviour a study needs, because a run that abandoned six completed stages over one
malformed configuration has thrown away the evidence.

**Width is bounded, always.** :func:`build_stage_executor` refuses a width above
:data:`~aqrp.research.policy.MAX_WORKER_WIDTH`, so a plan with a forty-way branch
cannot create forty threads by declaring forty branches. There is no unbounded mode
and no "one per core": the number is finite and written down in the plan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.optimization.parallel import EvaluationExecutor, SequentialExecutor, ThreadedExecutor
from aqrp.research.enums import ExecutionMode
from aqrp.research.errors import ResearchPlanError
from aqrp.research.policy import MAX_WORKER_WIDTH

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from aqrp.research.policy import ResearchPolicy

__all__ = ["StageExecutor", "build_stage_executor", "close_executor", "run_wave"]

#: The executor protocol this module runs stages through. An alias for Module 021's,
#: rather than a second protocol with the same shape: the two layers need identical
#: in-order semantics, and a caller who implemented one has implemented both.
StageExecutor = EvaluationExecutor


def build_stage_executor(policy: ResearchPolicy) -> EvaluationExecutor:
    """Return the executor a policy asks for.

    Args:
        policy: The plan's declared execution policy.

    Returns:
        A :class:`~aqrp.optimization.parallel.SequentialExecutor` under
        ``SEQUENTIAL``, and a bounded
        :class:`~aqrp.optimization.parallel.ThreadedExecutor` under
        ``BOUNDED_PARALLEL``. The sequential one is the reference implementation and
        the thing a parallel run is compared against.

    Raises:
        ResearchPlanError: If the declared width exceeds
            :data:`~aqrp.research.policy.MAX_WORKER_WIDTH`. The policy already
            refuses a width below two, so between them the width is always in range
            and never unbounded.

    Example:
        >>> from aqrp.research.policy import ResearchPolicy
        >>> build_stage_executor(ResearchPolicy()).width
        1
        >>> wide = ResearchPolicy(execution_mode=ExecutionMode.BOUNDED_PARALLEL, max_workers=4)
        >>> build_stage_executor(wide).width
        4
    """
    if policy.execution_mode is ExecutionMode.SEQUENTIAL:
        return SequentialExecutor()
    width = policy.effective_width
    if width > MAX_WORKER_WIDTH:
        message = "a bounded parallel executor will not be wider than the declared ceiling"
        raise ResearchPlanError(message, context={"requested": width, "ceiling": MAX_WORKER_WIDTH})
    return ThreadedExecutor(width=width)


def run_wave(
    executor: EvaluationExecutor,
    work: Callable[[str], Any],
    names: Sequence[str],
) -> list[Any]:
    """Run one wave of independent stages and return the results in canonical order.

    Args:
        executor: What runs the work.
        work: What to do with one step name.
        names: The step names, already in the graph's canonical order.

    Returns:
        One entry per name, in the same order: the handler's return value, or the
        exception it raised. Exceptions are returned rather than raised so that one
        failed stage never cancels the wave.

    Example:
        >>> from aqrp.optimization.parallel import SequentialExecutor
        >>> run_wave(SequentialExecutor(), str.upper, ["b", "a"])
        ['B', 'A']
    """
    return executor.run(work, list(names))


def close_executor(executor: EvaluationExecutor) -> None:
    """Release an executor's threads, if it holds any.

    Args:
        executor: The executor.

    Note:
        Written as a function rather than assumed of the protocol because
        :class:`~aqrp.optimization.parallel.SequentialExecutor` holds nothing and has
        no ``close``. A run that finished with a thread pool still open would keep a
        process alive after its study had ended, which is the kind of bug that only
        shows up in a scheduler.
    """
    closer = getattr(executor, "close", None)
    if callable(closer):
        closer()
