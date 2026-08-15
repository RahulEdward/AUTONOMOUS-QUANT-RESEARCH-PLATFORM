"""A generic, type-safe registry.

The platform is extension-driven: indicators, strategies, optimisers, metrics,
report sections and data adapters are all "one of many named implementations of
a contract". Rather than reimplementing name-to-implementation lookup in each
of those packages, they instantiate a :class:`Registry`.

Behaviour that every registry in the platform therefore shares:

* registration is explicit and refuses silent overwrites, because two
  strategies answering to the same name is a mistake that would otherwise
  surface as a mysteriously wrong backtest;
* lookup failures list the available names, which turns a typo from a
  debugging session into a one-line fix;
* a registry can be frozen once wiring is complete, so late registration -
  which would make behaviour depend on import order - is impossible.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.core.errors import DuplicateRegistrationError, LifecycleError, NotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

__all__ = ["Registry"]


class Registry[T]:
    """A frozen-on-demand mapping from name to implementation.

    Args:
        kind: Noun describing what is registered, used in error messages
            (``"indicator"`` produces "unknown indicator: rsi_14").

    Example:
        >>> registry: Registry[type] = Registry("indicator")
        >>> @registry.register("sma")
        ... class SimpleMovingAverage:
        ...     pass
        >>> registry.get("sma") is SimpleMovingAverage
        True
        >>> registry.names()
        ('sma',)
    """

    def __init__(self, kind: str) -> None:
        """Initialise an empty registry.

        Args:
            kind: Noun describing the registered concept.
        """
        self._kind = kind
        self._items: dict[str, T] = {}
        self._frozen = False

    @property
    def kind(self) -> str:
        """Return the noun describing what this registry holds."""
        return self._kind

    @property
    def frozen(self) -> bool:
        """Return whether the registry rejects further registration."""
        return self._frozen

    def register(self, name: str, item: T | None = None) -> Callable[[T], T] | T:
        """Register an implementation under ``name``.

        Usable directly or as a decorator:

            registry.register("sma", SimpleMovingAverage)

            @registry.register("sma")
            class SimpleMovingAverage: ...

        Args:
            name: The lookup key. Must be unique within this registry.
            item: The implementation. Omit to use the decorator form.

        Returns:
            The registered item, or - in decorator form - a decorator that
            registers and returns its argument unchanged.

        Raises:
            DuplicateRegistrationError: If ``name`` is already registered.
            LifecycleError: If the registry has been frozen.
        """
        if item is None:

            def decorator(target: T) -> T:
                self._insert(name, target)
                return target

            return decorator

        self._insert(name, item)
        return item

    def replace(self, name: str, item: T) -> None:
        """Register ``item`` under ``name``, overwriting any existing entry.

        Overwriting is a deliberate, separately named operation so that it can
        never happen by accident. Its legitimate uses are test doubles and
        operator-directed overrides.

        Args:
            name: The lookup key.
            item: The replacement implementation.

        Raises:
            LifecycleError: If the registry has been frozen.
        """
        self._ensure_mutable(name)
        self._items[name] = item

    def get(self, name: str) -> T:
        """Look up an implementation.

        Args:
            name: The lookup key.

        Returns:
            The registered implementation.

        Raises:
            NotFoundError: If nothing is registered under ``name``. The error
                context lists the available names.
        """
        try:
            return self._items[name]
        except KeyError as exc:
            message = f"unknown {self._kind}"
            raise NotFoundError(
                message,
                context={"name": name, "available": list(self.names())},
                cause=exc,
            ) from exc

    def get_or_none(self, name: str) -> T | None:
        """Look up an implementation without raising.

        Args:
            name: The lookup key.

        Returns:
            The implementation, or ``None`` when absent. Use this only where
            absence is an expected branch; prefer :meth:`get` otherwise so the
            failure carries context.
        """
        return self._items.get(name)

    def names(self) -> tuple[str, ...]:
        """Return the registered names in sorted order.

        Returns:
            A deterministic tuple of names. Sorting matters: it is what makes
            ``aqrp plugins list`` and generated documentation stable across
            runs regardless of import order.
        """
        return tuple(sorted(self._items))

    def items(self) -> Mapping[str, T]:
        """Return a snapshot mapping of every registration.

        Returns:
            A new dict; mutating it does not affect the registry.
        """
        return dict(self._items)

    def freeze(self) -> None:
        """Reject all further registration.

        Called by the composition root once wiring is complete. After freezing,
        the set of implementations is a property of the deployment rather than
        of whatever happened to be imported.
        """
        self._frozen = True

    def _insert(self, name: str, item: T) -> None:
        """Insert a new entry, rejecting duplicates.

        Args:
            name: The lookup key.
            item: The implementation.

        Raises:
            DuplicateRegistrationError: If ``name`` is taken.
            LifecycleError: If the registry has been frozen.
        """
        self._ensure_mutable(name)
        if name in self._items:
            message = f"duplicate {self._kind} registration"
            raise DuplicateRegistrationError(
                message,
                context={"name": name, "existing": repr(self._items[name])},
            )
        self._items[name] = item

    def _ensure_mutable(self, name: str) -> None:
        """Raise if the registry is frozen.

        Args:
            name: The key being written, included in the error context.

        Raises:
            LifecycleError: If the registry has been frozen.
        """
        if self._frozen:
            message = f"{self._kind} registry is frozen"
            raise LifecycleError(message, context={"name": name})

    def __contains__(self, name: object) -> bool:
        """Return whether ``name`` is registered."""
        return name in self._items

    def __iter__(self) -> Iterator[str]:
        """Iterate registered names in sorted order."""
        return iter(self.names())

    def __len__(self) -> int:
        """Return the number of registrations."""
        return len(self._items)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"Registry(kind={self._kind!r}, size={len(self._items)}, frozen={self._frozen})"
