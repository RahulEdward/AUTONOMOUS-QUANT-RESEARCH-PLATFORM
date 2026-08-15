"""A synchronous, in-process event bus.

Research pipelines need observation points that do not become coupling points.
An optimiser should not import the reporting package to announce that a
generation finished, and the reporting package should not have to be present
for the optimiser to run. Events invert that: producers publish facts,
consumers subscribe to the ones they care about, and neither knows the other.

The bus is deliberately **synchronous and ordered**. Asynchronous delivery
would make the observable event order depend on the scheduler, which would
destroy the reproducibility that the rest of the platform works hard to
guarantee. Handlers that need to do slow work enqueue it themselves.

Delivery follows the event class hierarchy: subscribing to a base class
receives every subclass, which is what allows an audit sink to record
``Event`` while a specific report listens only for ``OptimizationFinished``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["Event", "EventBus", "Subscription"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """Base class for every event published on the bus.

    Events are immutable value objects: a handler cannot mutate what a later
    handler sees, so delivery order affects nothing but the handlers' own side
    effects.

    Attributes:
        occurred_at: When the fact happened, in UTC. Defaults to publication
            time; simulation code overrides it with simulated time so that
            recorded event streams replay identically.
        source: Name of the component that published the event.
        metadata: Free-form structured detail for consumers that want more than
            the typed fields, without forcing every producer to define a
            subclass for each variation.
    """

    occurred_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    source: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class Subscription:
    """Handle returned by :meth:`EventBus.subscribe`.

    Holding a handle - rather than requiring the caller to keep the original
    function around to unsubscribe - is what makes it practical to subscribe
    with a lambda or a bound method and still detach cleanly.
    """

    __slots__ = ("_active", "_bus", "_event_type", "_handler")

    def __init__(
        self,
        bus: EventBus,
        event_type: type[Event],
        handler: Callable[[Any], None],
    ) -> None:
        """Initialise the handle.

        Args:
            bus: The bus holding the subscription.
            event_type: The subscribed event class.
            handler: The subscribed callable.
        """
        self._bus = bus
        self._event_type = event_type
        self._handler = handler
        self._active = True

    @property
    def active(self) -> bool:
        """Return whether the subscription is still receiving events."""
        return self._active

    def unsubscribe(self) -> None:
        """Detach the handler. Idempotent."""
        if self._active:
            self._bus.unsubscribe(self._event_type, self._handler)
            self._active = False

    def __enter__(self) -> Subscription:
        """Enter a context that unsubscribes on exit."""
        return self

    def __exit__(self, *_exc_info: object) -> None:
        """Unsubscribe when leaving the context."""
        self.unsubscribe()


class EventBus:
    """Synchronous publish/subscribe dispatcher.

    Example:
        >>> @dataclass(frozen=True, slots=True, kw_only=True)
        ... class FoldCompleted(Event):
        ...     fold: int = 0
        >>> bus = EventBus()
        >>> seen: list[int] = []
        >>> _ = bus.subscribe(FoldCompleted, lambda e: seen.append(e.fold))
        >>> bus.publish(FoldCompleted(fold=3))
        1
        >>> seen
        [3]
    """

    def __init__(self, *, on_error: Callable[[Event, Exception], None] | None = None) -> None:
        """Create a bus.

        Args:
            on_error: Invoked when a handler raises. The kernel cannot log -
                logging lives two layers up - so failures are reported through
                this callback, which the composition root wires to the logging
                subsystem. When it is ``None`` handler exceptions propagate,
                which is the right default for tests: a silently swallowed
                handler error is worse than a noisy one.
        """
        self._handlers: dict[type[Event], list[Callable[[Any], None]]] = {}
        self._on_error = on_error

    def subscribe[E: Event](
        self,
        event_type: type[E],
        handler: Callable[[E], None],
    ) -> Subscription:
        """Register a handler for an event class and its subclasses.

        Args:
            event_type: The class to listen for.
            handler: Callable invoked with each matching event. Handlers are
                invoked in subscription order, which keeps delivery
                deterministic.

        Returns:
            A handle that detaches the handler.
        """
        self._handlers.setdefault(event_type, []).append(handler)
        return Subscription(self, event_type, handler)

    def unsubscribe(self, event_type: type[Event], handler: Callable[[Any], None]) -> None:
        """Detach a handler.

        Args:
            event_type: The class the handler was registered for.
            handler: The handler to remove. Removing an unregistered handler is
                a no-op, so shutdown paths need no bookkeeping.
        """
        handlers = self._handlers.get(event_type)
        if not handlers:
            return
        try:
            handlers.remove(handler)
        except ValueError:
            return
        if not handlers:
            del self._handlers[event_type]

    def publish(self, event: Event) -> int:
        """Deliver an event to every matching handler.

        Args:
            event: The event to deliver. Handlers registered for the event's
                class and for any of its base classes are invoked, most-derived
                first.

        Returns:
            The number of handlers invoked, which lets a producer cheaply skip
            expensive event construction when nothing is listening.

        Raises:
            Exception: Whatever a handler raised, when no ``on_error`` callback
                was supplied at construction time.
        """
        delivered = 0
        for event_type in type(event).__mro__:
            # The MRO also contains `object` and any mixins; only Event
            # subclasses can carry subscriptions.
            if not issubclass(event_type, Event):
                continue
            for handler in tuple(self._handlers.get(event_type, ())):
                delivered += 1
                try:
                    handler(event)
                except Exception as exc:
                    if self._on_error is None:
                        raise
                    self._on_error(event, exc)
        return delivered

    def subscriber_count(self, event_type: type[Event] | None = None) -> int:
        """Return how many handlers are attached.

        Args:
            event_type: Restrict the count to one event class. When ``None``,
                every handler on the bus is counted.

        Returns:
            The number of attached handlers.
        """
        if event_type is not None:
            return len(self._handlers.get(event_type, ()))
        return sum(len(handlers) for handlers in self._handlers.values())

    def clear(self) -> None:
        """Detach every handler. Used between test cases and on shutdown."""
        self._handlers.clear()

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"EventBus(event_types={len(self._handlers)}, handlers={self.subscriber_count()})"
