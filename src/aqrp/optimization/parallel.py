"""Running candidate evaluations at once, without letting the schedule decide anything.

Candidate evaluations are independent by construction: each is one strategy, one
dataset segment and one set of parameters, and none of them can see another. So they
can be run concurrently. The only thing that matters is that concurrency changes
*when* work happens and nothing else.

**Four properties hold whatever the width.** The candidates a searcher proposes are
the same, because they are drawn from the specification and the seed and never from
a result. Their identities are the same, because a candidate identity is derived from
its configuration alone. The recorded order is the same, because results are
reassembled in **proposal order** rather than completion order. And the selection is
the same, because it ranks on values with ties broken by candidate identifier.

**The executor returns results in the order it was given work.** That is the whole
contract. :class:`SequentialExecutor` satisfies it trivially and is the default;
:class:`ThreadedExecutor` satisfies it by holding a future per item and reading them
back in order. Nothing here uses a completion queue, and nothing tells a searcher
about a candidate before the ones proposed ahead of it.

**Exceptions travel with their item.** An executor never swallows one and never lets
one failed evaluation cancel the batch. The engine turns each into a recorded
candidate with its stage and reason - which is the behaviour a study needs, because a
run that abandoned four hundred candidates over one malformed configuration has
thrown away the evidence.

**Threads, not processes.** A process pool would need every candidate's data,
strategy factory and configuration to be picklable, which a caller's factory is
frequently not. Threads give real concurrency for the parts of a backtest that
release the interpreter lock - the NumPy arithmetic that dominates a replay - without
imposing that constraint. A caller who wants process-level parallelism implements
this protocol over their own pool; nothing else in the package changes.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Protocol, TypeVar, runtime_checkable

from aqrp.optimization.errors import OptimizationConfigError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = ["EvaluationExecutor", "SequentialExecutor", "ThreadedExecutor", "build_executor"]

_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


@runtime_checkable
class EvaluationExecutor(Protocol):
    """Applies one function to several items, returning results in the given order."""

    def run(
        self, work: Callable[[_Item], _Result], items: Sequence[_Item]
    ) -> list[_Result | BaseException]:
        """Apply ``work`` to every item.

        Args:
            work: What to do with one item.
            items: The items, in the order the results must come back in.

        Returns:
            One entry per item, in the same order: the result, or the exception it
            raised. Exceptions are returned rather than raised so that one failed
            candidate never cancels the batch - the engine decides what a failure
            means, and its default is to record it and continue.
        """
        ...

    @property
    def width(self) -> int:
        """Return how many items may be in flight at once."""
        ...


class SequentialExecutor:
    """Runs one item at a time, in order. The default.

    Example:
        >>> SequentialExecutor().run(lambda value: value * 2, [1, 2, 3])
        [2, 4, 6]
    """

    __slots__ = ()

    @property
    def width(self) -> int:
        """Return one."""
        return 1

    def run(
        self, work: Callable[[_Item], _Result], items: Sequence[_Item]
    ) -> list[_Result | BaseException]:
        """Apply ``work`` to every item, one after another.

        Args:
            work: What to do with one item.
            items: The items.

        Returns:
            One entry per item, in order: the result or the exception it raised.
        """
        outcomes: list[_Result | BaseException] = []
        for item in items:
            try:
                outcomes.append(work(item))
            except Exception as error:  # noqa: BLE001 - the engine classifies, this only carries
                outcomes.append(error)
        return outcomes


class ThreadedExecutor:
    """Runs several items at once and reassembles them in the order they were given.

    Example:
        >>> with ThreadedExecutor(width=2) as executor:
        ...     executor.run(lambda value: value * 2, [1, 2, 3])
        [2, 4, 6]
    """

    __slots__ = ("_pool", "_width")

    def __init__(self, *, width: int) -> None:
        """Build an executor.

        Args:
            width: How many items may be in flight at once.

        Raises:
            OptimizationConfigError: If the width is not positive.
        """
        if width < 1:
            message = "a parallel executor must be allowed at least one evaluation at a time"
            raise OptimizationConfigError(message, context={"width": width})
        self._width = width
        self._pool = ThreadPoolExecutor(max_workers=width, thread_name_prefix="aqrp-optimize")

    @property
    def width(self) -> int:
        """Return how many items may be in flight at once."""
        return self._width

    def run(
        self, work: Callable[[_Item], _Result], items: Sequence[_Item]
    ) -> list[_Result | BaseException]:
        """Apply ``work`` to every item concurrently.

        Args:
            work: What to do with one item.
            items: The items, in the order the results must come back in.

        Returns:
            One entry per item, in **submission order** - never completion order -
            so that the candidate table a parallel run produces is byte-identical to
            the one a sequential run produces.
        """
        futures = [self._pool.submit(work, item) for item in items]
        outcomes: list[_Result | BaseException] = []
        for future in futures:
            try:
                outcomes.append(future.result())
            except Exception as error:  # noqa: BLE001 - the engine classifies, this only carries
                outcomes.append(error)
        return outcomes

    def close(self) -> None:
        """Shut the pool down, waiting for work in flight."""
        self._pool.shutdown(wait=True)

    def __enter__(self) -> ThreadedExecutor:
        """Return the executor, for use as a context manager."""
        return self

    def __exit__(self, *_: object) -> None:
        """Shut the pool down."""
        self.close()

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ThreadedExecutor(width={self._width})"


def build_executor(width: int) -> EvaluationExecutor:
    """Return the executor a budget's parallel width implies.

    Args:
        width: How many evaluations may run at once.

    Returns:
        A :class:`SequentialExecutor` at width one - which is the default, because
        concurrency a caller did not ask for is concurrency nobody sized - and a
        :class:`ThreadedExecutor` above it.

    Example:
        >>> build_executor(1).width
        1
        >>> executor = build_executor(4)
        >>> executor.width
        4
    """
    return SequentialExecutor() if width <= 1 else ThreadedExecutor(width=width)
