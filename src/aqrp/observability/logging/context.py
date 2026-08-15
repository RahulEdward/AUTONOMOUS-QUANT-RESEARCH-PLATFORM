"""Ambient log context.

A research run produces log records from dozens of components across several
processes. A record saying "fold complete" is worthless unless it also says
*which run*, *which experiment* and *which fold*. Threading those identifiers
through every function signature would be intolerable, and passing them as an
explicit argument to every log call guarantees they will be forgotten.

Context variables solve this: the composition root binds the run identifier
once, and every record emitted inside that scope carries it automatically.

:class:`contextvars.ContextVar` is used rather than thread-local storage
because it also propagates correctly into ``asyncio`` tasks and is *copied*
rather than shared when a task is spawned - so a nested scope cannot leak its
bindings back into its parent.
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.identifiers import short_token

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = [
    "CORRELATION_ID",
    "EXPERIMENT_ID",
    "REQUEST_ID",
    "RUN_ID",
    "SESSION_ID",
    "bind_context",
    "clear_context",
    "correlation_id",
    "current_context",
    "new_correlation_id",
    "new_request_id",
    "request_scope",
    "research_scope",
    "set_context",
]

# The default is an immutable empty mapping rather than a dict literal: a
# mutable default on a ContextVar is shared by every context that never set the
# variable, so one stray in-place update would leak bindings process-wide.
_EMPTY: Mapping[str, Any] = MappingProxyType({})

_LOG_CONTEXT: ContextVar[Mapping[str, Any]] = ContextVar("aqrp_log_context", default=_EMPTY)


def current_context() -> Mapping[str, Any]:
    """Return the bindings visible at this point in the call stack.

    Returns:
        A snapshot copy. Callers cannot mutate the live context by accident,
        which matters because a mutation would be invisible to the ``reset``
        that ends the enclosing scope.
    """
    return dict(_LOG_CONTEXT.get())


@contextlib.contextmanager
def bind_context(**values: Any) -> Iterator[Mapping[str, Any]]:
    """Bind values for the duration of a scope.

    Args:
        **values: Bindings to add. Existing keys are shadowed, not replaced, so
            an inner scope can override ``component`` and the outer value is
            restored on exit.

    Yields:
        The merged context in effect inside the scope.

    Example:
        >>> with bind_context(run_id="run-1"):
        ...     with bind_context(fold=3):
        ...         sorted(current_context().items())
        [('fold', 3), ('run_id', 'run-1')]
        >>> current_context()
        {}
    """
    merged = {**_LOG_CONTEXT.get(), **values}
    token = _LOG_CONTEXT.set(merged)
    try:
        yield merged
    finally:
        _LOG_CONTEXT.reset(token)


def set_context(**values: Any) -> None:
    """Bind values for the remainder of the current context.

    Unlike :func:`bind_context` this does not unbind. It exists for the
    composition root, which binds process-wide identifiers once at start-up and
    has no scope to exit.

    Args:
        **values: Bindings to add.
    """
    _LOG_CONTEXT.set({**_LOG_CONTEXT.get(), **values})


def clear_context() -> None:
    """Remove every binding.

    Used between test cases and between runs inside a long-lived worker
    process, where leftover bindings would mislabel the next run's records.
    """
    _LOG_CONTEXT.set(_EMPTY)


# ------------------------------------------------------------------------------
# Named identifiers
#
# Four identifiers recur throughout the platform and are bound often enough to
# deserve named helpers. Named binders rather than raw `bind_context` calls give
# them one spelling: a field bound as `correlation_id` in one module and
# `correlationId` in another produces logs that cannot be joined, and nothing
# catches it because both are valid strings.
# ------------------------------------------------------------------------------

#: The field a run's identifier is bound under.
RUN_ID: Final[str] = "run_id"

#: The field an experiment's identifier is bound under.
EXPERIMENT_ID: Final[str] = "experiment_id"

#: The field a research session's identifier is bound under.
SESSION_ID: Final[str] = "session_id"

#: The field a cross-process correlation identifier is bound under. Survives a
#: hop between processes or services, which is what distinguishes it from a
#: request id.
CORRELATION_ID: Final[str] = "correlation_id"

#: The field a single inbound request's identifier is bound under.
REQUEST_ID: Final[str] = "request_id"


@contextlib.contextmanager
def research_scope(
    *,
    session_id: str = "",
    experiment_id: str = "",
    correlation_id: str = "",
    **values: Any,
) -> Iterator[Mapping[str, Any]]:
    """Bind the research identifiers for the duration of a scope.

    The scope a study runs inside. Every record emitted within it - by any
    component, at any depth, including inside an ``asyncio`` task - carries the
    session and experiment it belongs to, without a single function signature
    mentioning them.

    Args:
        session_id: The research session.
        experiment_id: The experiment being run.
        correlation_id: Identifier tying this work to activity elsewhere.
            Generated when omitted, so a scope always has one to propagate.
        **values: Further bindings.

    Yields:
        The merged context in effect inside the scope.

    Example:
        >>> with research_scope(experiment_id="exp-1") as scope:
        ...     sorted(scope)[:2]
        ['correlation_id', 'experiment_id']
    """
    bindings: dict[str, Any] = dict(values)
    if session_id:
        bindings[SESSION_ID] = session_id
    if experiment_id:
        bindings[EXPERIMENT_ID] = experiment_id
    bindings[CORRELATION_ID] = correlation_id or new_correlation_id()

    with bind_context(**bindings) as merged:
        yield merged


@contextlib.contextmanager
def request_scope(
    *,
    request_id: str = "",
    correlation_id: str = "",
    **values: Any,
) -> Iterator[Mapping[str, Any]]:
    """Bind the identifiers for one inbound request.

    Args:
        request_id: This request's identifier; generated when omitted.
        correlation_id: The caller's correlation identifier, when it supplied
            one. A caller-supplied value is propagated unchanged - that is the
            whole point of a correlation id - and a fresh one is minted only
            when the request arrived without.
        **values: Further bindings.

    Yields:
        The merged context in effect inside the scope.

    Example:
        >>> with request_scope(correlation_id="corr-abc") as scope:
        ...     scope["correlation_id"]
        'corr-abc'
    """
    bindings: dict[str, Any] = dict(values)
    bindings[REQUEST_ID] = request_id or new_request_id()
    bindings[CORRELATION_ID] = correlation_id or new_correlation_id()

    with bind_context(**bindings) as merged:
        yield merged


def new_correlation_id() -> str:
    """Return a fresh correlation identifier.

    Returns:
        An identifier such as ``corr-9f2c41ab``. Random rather than sequential
        so that two processes minting identifiers concurrently cannot collide,
        and short enough to read in a terminal.
    """
    return f"corr-{short_token()}"


def new_request_id() -> str:
    """Return a fresh request identifier.

    Returns:
        An identifier such as ``req-9f2c41ab``.
    """
    return f"req-{short_token()}"


def correlation_id() -> str:
    """Return the correlation identifier in scope, if any.

    Returns:
        The bound identifier, or an empty string. Read by an outbound client
        wanting to propagate it, which is the only reason to look it up rather
        than let the formatter attach it.
    """
    return str(current_context().get(CORRELATION_ID, ""))
