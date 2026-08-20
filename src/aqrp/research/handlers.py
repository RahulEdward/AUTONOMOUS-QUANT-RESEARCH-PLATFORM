"""What performs a stage, and the register that says which one performs which.

A plan names an *operation* - a string like ``"backtest.run"``. A
:class:`StageRegistry` maps that string to a callable. The indirection is the whole
point: a plan is a document, it must survive being written to disk and read back in
another process a year later, and a function object survives none of that.

**Registration is explicit and a name is claimed once.** Registering a second
handler under a name already taken is refused rather than silently overwriting,
because the failure mode of overwriting is a run that executed something other than
what its plan says, with nothing anywhere recording the substitution. A caller who
genuinely wants to replace one says so with ``replace=True``, which is visible at the
call site.

**A missing handler is found before anything runs.**
:meth:`StageRegistry.check_plan` resolves every operation a plan names, at validation
time, so a plan with a typo in its ninth stage fails in the first second rather than
after eight stages of real work.

**A handler's return value is checked.** A callable that returns something other than
a :class:`~aqrp.research.context.StageOutcome` is a contract breach, reported as one
and never coerced. Coercing it would mean guessing what the handler meant, and a
guess about what a research stage produced is the least defensible guess in the
platform.

**The registry is not a plugin system and does not discover anything.** There is no
scan of a namespace, no entry-point lookup and no import-by-convention. Handlers are
registered by the caller or by :func:`~aqrp.research.adapters.default_registry`,
which registers the ten adapters onto the modules below this one and is itself
explicit, line by line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.research.context import StageOutcome
from aqrp.research.errors import StageHandlerError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from aqrp.research.context import StageContext
    from aqrp.research.plan import ResearchPlan

__all__ = ["StageHandler", "StageRegistry"]


@runtime_checkable
class StageHandler(Protocol):
    """Performs one stage.

    A plain function satisfies this, which is deliberate: the simplest handler in the
    simplest plan should be a def, not a class with one method.
    """

    def __call__(self, context: StageContext) -> StageOutcome:
        """Perform the stage.

        Args:
            context: Everything the stage was given - its step, its resolved inputs,
                its seed, the plan's declared configuration, the live resources and
                the cancellation token.

        Returns:
            What it produced. Exactly the output keys the step declared, or the
            orchestrator records the stage as incomplete.

        Raises:
            Exception: Anything. The orchestrator catches it, records a ``FAILED``
                stage carrying the type and message, and applies the plan's failure
                policy. A handler is never asked to translate its own failure into a
                research outcome, because a handler that decided its own failure was
                acceptable is a failure converted into a success.
        """
        ...


class StageRegistry:
    """Which callable performs which named operation.

    Example:
        >>> from aqrp.research.context import StageOutcome
        >>> registry = StageRegistry()
        >>> registry.register("noop", lambda context: StageOutcome())
        >>> registry.knows("noop")
        True
        >>> sorted(registry.operations())
        ['noop']
        >>> registry.register("noop", lambda context: StageOutcome())
        Traceback (most recent call last):
        ...
        aqrp.research.errors.StageHandlerError: an operation name is claimed once...
    """

    __slots__ = ("_handlers",)

    def __init__(
        self,
        handlers: Mapping[str, Callable[[StageContext], StageOutcome]] | None = None,
    ) -> None:
        """Build a registry.

        Args:
            handlers: Initial handlers, by operation name.

        Raises:
            StageHandlerError: If a name is blank.
        """
        self._handlers: dict[str, Callable[[StageContext], StageOutcome]] = {}
        for name, handler in (handlers or {}).items():
            self.register(name, handler)

    def register(
        self,
        operation: str,
        handler: Callable[[StageContext], StageOutcome],
        *,
        replace: bool = False,
    ) -> None:
        """Claim one operation name.

        Args:
            operation: The name a plan will use.
            handler: What performs it.
            replace: Whether to replace an existing registration. Visible at the call
                site on purpose: a silent overwrite means a run executed something
                other than what its plan names, and nothing would record it.

        Raises:
            StageHandlerError: If the name is blank, if the handler is not callable,
                or if the name is taken and ``replace`` is not set.
        """
        if not operation.strip():
            message = "an operation must have a name"
            raise StageHandlerError(message, context={"field": "operation"})
        # Widened to ``object`` on purpose: the annotation says "callable", and
        # nothing checks a caller's annotation at runtime. The check below is
        # unreachable to a type checker and entirely reachable to anyone who passes a
        # string by mistake.
        candidate: object = handler
        if not callable(candidate):
            message = "a stage handler must be callable"
            raise StageHandlerError(
                message, context={"operation": operation, "type": type(candidate).__name__}
            )
        if operation in self._handlers and not replace:
            message = "an operation name is claimed once; pass replace=True to override"
            raise StageHandlerError(message, context={"operation": operation})
        self._handlers[operation] = handler

    def resolve(self, operation: str) -> Callable[[StageContext], StageOutcome]:
        """Return the handler for one operation.

        Args:
            operation: The name.

        Returns:
            The handler.

        Raises:
            StageHandlerError: If nothing is registered under the name. The known
                names are in the context, sorted, because the overwhelmingly common
                cause is a typo and the fix is visible in the list.
        """
        try:
            return self._handlers[operation]
        except KeyError as error:
            message = "no handler is registered for that operation"
            raise StageHandlerError(
                message,
                context={"operation": operation, "known": sorted(self._handlers)},
                cause=error,
            ) from error

    def knows(self, operation: str) -> bool:
        """Return whether an operation has a handler.

        Args:
            operation: The name.

        Returns:
            Whether it is registered.
        """
        return operation in self._handlers

    def operations(self) -> tuple[str, ...]:
        """Return every registered operation name, sorted."""
        return tuple(sorted(self._handlers))

    def check_plan(self, plan: ResearchPlan) -> None:
        """Refuse a plan naming an operation this registry cannot perform.

        Args:
            plan: The plan.

        Raises:
            StageHandlerError: If any step names an unregistered operation. Every
                missing name is reported at once rather than the first: a caller
                fixing a plan wants the whole list, and finding them one run at a
                time costs one run each.
        """
        missing = sorted(
            {step.stage.operation for step in plan.steps if not self.knows(step.stage.operation)}
        )
        if missing:
            message = "the plan names operations no handler is registered for"
            raise StageHandlerError(
                message, context={"missing": missing, "known": list(self.operations())}
            )

    def invoke(self, operation: str, context: StageContext) -> StageOutcome:
        """Run one stage and check what came back.

        Args:
            operation: The name.
            context: What the handler is given.

        Returns:
            The outcome.

        Raises:
            StageHandlerError: If the operation is unregistered, or if the handler
                returned something that is not a
                :class:`~aqrp.research.context.StageOutcome`. Never coerced: a guess
                about what a research stage produced is not a guess worth making.
        """
        # Widened to ``object`` for the same reason ``register`` widens its argument:
        # a handler is a caller's own function and nothing checks its return
        # annotation. Coercing whatever came back would mean guessing what a research
        # stage produced, which is the least defensible guess in the package.
        outcome: object = self.resolve(operation)(context)
        if not isinstance(outcome, StageOutcome):
            message = "a stage handler must return a StageOutcome"
            raise StageHandlerError(
                message,
                context={
                    "operation": operation,
                    "step": context.step.name,
                    "returned": type(outcome).__name__,
                },
            )
        return outcome

    def extend(self, other: StageRegistry, *, replace: bool = False) -> StageRegistry:
        """Return a new registry holding both sets of handlers.

        Args:
            other: The registry to merge in.
            replace: Whether ``other`` may override names this one holds.

        Returns:
            A new registry. Neither input is changed.

        Raises:
            StageHandlerError: If the two claim a name and ``replace`` is not set.
        """
        merged = StageRegistry(dict(self._handlers))
        for name in other.operations():
            merged.register(name, other.resolve(name), replace=replace)
        return merged

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The operation names and how many there are. The callables themselves are
            named and never rendered.
        """
        return {"count": len(self._handlers), "operations": list(self.operations())}

    def __contains__(self, operation: object) -> bool:
        """Return whether an operation name is registered."""
        return operation in self._handlers

    def __iter__(self) -> Iterator[str]:
        """Iterate the registered operation names, sorted."""
        return iter(self.operations())

    def __len__(self) -> int:
        """Return how many handlers are registered."""
        return len(self._handlers)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"StageRegistry({list(self.operations())!r})"
