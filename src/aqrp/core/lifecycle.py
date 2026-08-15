"""Component lifecycle: deterministic start-up, shutdown and health.

Long-running parts of the platform (data feeds, database pools, agent loops,
metric exporters) acquire resources that must be released in the reverse of the
order they were acquired. Doing that ad hoc produces the classic failure mode
where a shutdown path uses a connection that a previous ``finally`` block
already closed.

:class:`LifecycleManager` makes the ordering explicit and total:

* components start in registration order, which is the order the composition
  root wired them, which is dependency order;
* they stop in exactly the reverse order;
* a failure during start-up rolls back everything already started;
* a failure during shutdown does not prevent the remaining components from
  stopping - all errors are collected and reported together.

Components are plain objects satisfying :class:`Component`; no base class is
required, so an adapter can be a lifecycle participant without inheriting from
platform code.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.core.errors import LifecycleError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

__all__ = [
    "Component",
    "ComponentState",
    "HealthReport",
    "HealthStatus",
    "LifecycleManager",
]


class ComponentState(enum.StrEnum):
    """Where a component is in its lifecycle.

    ``StrEnum`` is used so the value serialises directly into JSON logs and API
    payloads without a conversion step.
    """

    CREATED = "created"
    """Constructed but not started; holds no resources."""

    STARTING = "starting"
    """Start-up in progress. Observed only from another thread or on failure."""

    RUNNING = "running"
    """Started and holding its resources."""

    STOPPING = "stopping"
    """Shutdown in progress."""

    STOPPED = "stopped"
    """Cleanly shut down; resources released. Restart is permitted."""

    FAILED = "failed"
    """Start-up or shutdown raised. The component is not usable."""


class HealthStatus(enum.StrEnum):
    """Outcome of a health probe."""

    HEALTHY = "healthy"
    """Fully operational."""

    DEGRADED = "degraded"
    """Operational with reduced capability - a fallback path is in use."""

    UNHEALTHY = "unhealthy"
    """Not operational; dependent components should not be used."""


@dataclass(frozen=True, slots=True)
class HealthReport:
    """The result of probing one component.

    Attributes:
        component: Name of the probed component.
        status: The probe outcome.
        detail: Human-readable explanation, required for non-healthy statuses
            so an operator never has to guess what "degraded" meant.
        data: Structured measurements supporting the verdict (queue depth,
            last-write age, connection count).
    """

    component: str
    status: HealthStatus
    detail: str = ""
    data: dict[str, object] = field(default_factory=dict)

    @property
    def healthy(self) -> bool:
        """Return whether the component reported full health."""
        return self.status is HealthStatus.HEALTHY


@runtime_checkable
class Component(Protocol):
    """A managed component with an explicit lifecycle.

    Implementations must make :meth:`start` and :meth:`stop` idempotent: the
    manager guarantees it will not call them redundantly, but crash-recovery
    paths and tests do, and an idempotent implementation turns a whole class of
    ordering bug into a no-op.
    """

    @property
    def name(self) -> str:
        """Return the stable component name used in logs and health reports."""
        ...

    def start(self) -> None:
        """Acquire resources and become operational."""
        ...

    def stop(self) -> None:
        """Release every resource acquired by :meth:`start`."""
        ...


class LifecycleManager:
    """Owns the ordered start-up and shutdown of a set of components.

    Example:
        >>> class Feed:
        ...     name = "feed"
        ...     started = False
        ...
        ...     def start(self) -> None:
        ...         self.started = True
        ...
        ...     def stop(self) -> None:
        ...         self.started = False
        >>> manager = LifecycleManager()
        >>> feed = manager.register(Feed())
        >>> manager.start()
        >>> feed.started
        True
        >>> manager.stop()
        >>> feed.started
        False
    """

    def __init__(self) -> None:
        """Create an empty manager."""
        self._components: list[Component] = []
        self._states: dict[str, ComponentState] = {}
        self._started: list[Component] = []
        self._running = False

    def register[C: Component](self, component: C) -> C:
        """Register a component, preserving dependency order.

        Args:
            component: The component to manage. Registration order is
                start-up order, so register a dependency before its dependents.

        Returns:
            The same component, so registration can wrap construction in a
            single expression.

        Raises:
            LifecycleError: If the manager is already running, or if a
                component with the same name is already registered.
        """
        if self._running:
            message = "cannot register a component while the manager is running"
            raise LifecycleError(message, context={"component": component.name})
        if component.name in self._states:
            message = "duplicate component name"
            raise LifecycleError(message, context={"component": component.name})
        self._components.append(component)
        self._states[component.name] = ComponentState.CREATED
        return component

    @property
    def running(self) -> bool:
        """Return whether :meth:`start` has completed without a later stop."""
        return self._running

    @property
    def components(self) -> Sequence[Component]:
        """Return the registered components in start-up order."""
        return tuple(self._components)

    def state_of(self, name: str) -> ComponentState:
        """Return the recorded state of a component.

        Args:
            name: The component name.

        Returns:
            The component's current lifecycle state.

        Raises:
            LifecycleError: If no component with that name is registered.
        """
        try:
            return self._states[name]
        except KeyError as exc:
            message = "unknown component"
            raise LifecycleError(message, context={"component": name}, cause=exc) from exc

    def start(self) -> None:
        """Start every registered component in registration order.

        Raises:
            LifecycleError: If any component fails to start. Components that
                had already started are stopped in reverse order before the
                error propagates, so a failed start-up never leaves the process
                holding half its resources.
        """
        if self._running:
            return
        for component in self._components:
            self._states[component.name] = ComponentState.STARTING
            try:
                component.start()
            except Exception as exc:
                self._states[component.name] = ComponentState.FAILED
                self._rollback()
                message = "component failed to start"
                raise LifecycleError(
                    message,
                    context={"component": component.name, "reason": str(exc)},
                    cause=exc,
                ) from exc
            self._states[component.name] = ComponentState.RUNNING
            self._started.append(component)
        self._running = True

    def stop(self) -> None:
        """Stop every started component in reverse registration order.

        Raises:
            LifecycleError: If one or more components failed to stop. Every
                component is given the chance to stop first; the errors are
                then reported together, because an operator needs to know about
                all leaked resources, not just the first.
        """
        failures = self._stop_started()
        self._running = False
        if failures:
            message = "one or more components failed to stop"
            raise LifecycleError(message, context={"failures": dict(failures)})

    def health(self) -> list[HealthReport]:
        """Probe every component that supports health reporting.

        Components expose health by implementing ``health() -> HealthReport``.
        Those that do not are reported from their lifecycle state alone, which
        is still meaningful: a stopped component is unhealthy by definition.

        Returns:
            One report per registered component, in registration order.
        """
        reports: list[HealthReport] = []
        for component in self._components:
            probe = getattr(component, "health", None)
            if callable(probe):
                reports.append(probe())
                continue
            state = self._states[component.name]
            status = (
                HealthStatus.HEALTHY
                if state is ComponentState.RUNNING
                else (HealthStatus.UNHEALTHY)
            )
            reports.append(
                HealthReport(
                    component=component.name,
                    status=status,
                    detail="" if status is HealthStatus.HEALTHY else f"state={state}",
                    data={"state": str(state)},
                )
            )
        return reports

    def _rollback(self) -> None:
        """Stop already-started components after a failed start-up."""
        self._stop_started()

    def _stop_started(self) -> dict[str, str]:
        """Stop started components in reverse order, collecting failures.

        Returns:
            A mapping of component name to error text for each failure.
        """
        failures: dict[str, str] = {}
        while self._started:
            component = self._started.pop()
            self._states[component.name] = ComponentState.STOPPING
            try:
                component.stop()
            except Exception as exc:  # noqa: BLE001 - every component must get its turn
                self._states[component.name] = ComponentState.FAILED
                failures[component.name] = str(exc)
            else:
                self._states[component.name] = ComponentState.STOPPED
        return failures

    def __iter__(self) -> Iterator[Component]:
        """Iterate registered components in start-up order."""
        return iter(self._components)

    def __len__(self) -> int:
        """Return the number of registered components."""
        return len(self._components)
