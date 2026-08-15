"""A small, explicit dependency-injection container.

Why a container at all, when Python has import statements? Because the
alternative to injection is module-level construction, and module-level
construction is what makes a codebase impossible to test: a strategy that
imports a concrete database client cannot be exercised without a database.

Why a *small* one? Because auto-wiring frameworks that inspect signatures and
guess at bindings move wiring errors from start-up to first use, and turn the
dependency graph into something you can only discover by running the program.
This container does exactly three things:

* holds bindings from a key to an instance or a factory,
* resolves them with a declared lifetime,
* refuses to resolve a cycle, naming the path it found.

Registration is always explicit and lives in :mod:`aqrp.bootstrap`, so the
entire dependency graph of a deployment is readable in one file.
"""

from __future__ import annotations

import enum
import threading
from typing import TYPE_CHECKING, Any, overload

from aqrp.core.errors import ContainerError, DependencyResolutionError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = ["Container", "Lifetime", "ServiceKey"]

type ServiceKey = type[Any] | str
"""How a binding is keyed.

Either by the type it provides - the normal case, which keeps resolution
type-safe - or by a string, for the cases where several instances of the same
type coexist (two data feeds, three log sinks).
"""


class Lifetime(enum.StrEnum):
    """How long a resolved instance lives."""

    SINGLETON = "singleton"
    """One instance per container tree. The default for stateless services,
    connection pools and anything expensive to build."""

    SCOPED = "scoped"
    """One instance per scope created with :meth:`Container.create_scope`. Used
    for per-run and per-request state: an experiment's seed scope, a request's
    correlation context."""

    TRANSIENT = "transient"
    """A fresh instance per resolution. Used for mutable objects that must not
    be shared, such as accumulators inside a parallel sweep."""


def _key_name(key: ServiceKey) -> str:
    """Render a key for error messages.

    Args:
        key: The service key.

    Returns:
        The type's qualified name, or the string key unchanged.
    """
    if isinstance(key, str):
        return key
    return f"{key.__module__}.{key.__qualname__}"


class _Binding:
    """A registered factory plus its lifetime."""

    __slots__ = ("factory", "lifetime")

    def __init__(self, factory: Callable[[Container], Any], lifetime: Lifetime) -> None:
        """Initialise the binding.

        Args:
            factory: Callable receiving the resolving container.
            lifetime: How long instances built by this factory live.
        """
        self.factory = factory
        self.lifetime = lifetime


class Container:
    """Registry of service bindings with lifetime-aware resolution.

    Example:
        >>> class Repo:
        ...     pass
        >>> class Service:
        ...     def __init__(self, repo: Repo) -> None:
        ...         self.repo = repo
        >>> container = Container()
        >>> container.register_instance(Repo, Repo())
        >>> container.register_factory(Service, lambda c: Service(c.resolve(Repo)))
        >>> container.resolve(Service).repo is container.resolve(Repo)
        True
    """

    def __init__(self, *, parent: Container | None = None, name: str = "root") -> None:
        """Create a container.

        Args:
            parent: Parent container whose bindings and singletons are visible
                here. Used by :meth:`create_scope`; not intended for direct use.
            name: Diagnostic name reported in errors and ``repr``.
        """
        self._parent = parent
        self._name = name
        self._bindings: dict[ServiceKey, _Binding] = {}
        self._instances: dict[ServiceKey, Any] = {}
        self._lock = threading.RLock()
        self._local = threading.local()
        self._sealed = False

    # -- registration ---------------------------------------------------------

    def register_instance(self, key: ServiceKey, instance: Any) -> None:
        """Bind an already-constructed object.

        Args:
            key: The type or name to bind.
            instance: The object to return on every resolution.

        Raises:
            ContainerError: If the key is already bound or the container is
                sealed.
        """
        with self._lock:
            self._ensure_open(key)
            self._reject_duplicate(key)
            self._instances[key] = instance
            self._bindings[key] = _Binding(lambda _: instance, Lifetime.SINGLETON)

    def register_factory(
        self,
        key: ServiceKey,
        factory: Callable[[Container], Any],
        *,
        lifetime: Lifetime = Lifetime.SINGLETON,
    ) -> None:
        """Bind a factory that builds the service on first use.

        Args:
            key: The type or name to bind.
            factory: Callable receiving the container that is resolving, so it
                can pull its own dependencies. Receiving the *resolving*
                container - not the registering one - is what makes scoped
                lifetimes work.
            lifetime: How long instances built by this factory live.

        Raises:
            ContainerError: If the key is already bound or the container is
                sealed.
        """
        with self._lock:
            self._ensure_open(key)
            self._reject_duplicate(key)
            self._bindings[key] = _Binding(factory, lifetime)

    def override(
        self,
        key: ServiceKey,
        factory: Callable[[Container], Any],
        *,
        lifetime: Lifetime = Lifetime.SINGLETON,
    ) -> None:
        """Replace an existing binding.

        Separate from :meth:`register_factory` so that accidental double
        registration remains an error while deliberate substitution - test
        doubles, operator overrides, plugin specialisation - stays a one-liner.

        Args:
            key: The type or name to rebind.
            factory: The replacement factory.
            lifetime: Lifetime of the replacement.

        Raises:
            ContainerError: If the container is sealed.
        """
        with self._lock:
            self._ensure_open(key)
            self._instances.pop(key, None)
            self._bindings[key] = _Binding(factory, lifetime)

    def seal(self) -> None:
        """Freeze the binding set.

        Called by the composition root once wiring is complete. Sealing turns
        "a plugin registered a service after start-up" from a heisenbug into an
        immediate, explicit error.
        """
        with self._lock:
            self._sealed = True

    # -- resolution -----------------------------------------------------------

    @overload
    def resolve[T](self, key: type[T]) -> T: ...

    @overload
    def resolve(self, key: str) -> Any: ...

    def resolve(self, key: ServiceKey) -> Any:
        """Resolve a service, constructing it if necessary.

        Args:
            key: The type or name to resolve.

        Returns:
            The service instance, typed as the requested class when resolving
            by type.

        Raises:
            DependencyResolutionError: If the key is unbound, or if resolving
                it re-enters itself. The cycle error names the full path, which
                is normally enough to see the design error without a debugger.
        """
        owner = self._owner_of(key)
        if owner is None:
            message = "no binding registered"
            raise DependencyResolutionError(
                message,
                context={
                    "key": _key_name(key),
                    "container": self._name,
                    "available": [_key_name(k) for k in self.keys()],
                },
            )

        binding = owner._bindings[key]  # noqa: SLF001 - same class, cooperating instances
        cache = self._cache_for(binding.lifetime, owner)
        if cache is not None and key in cache:
            return cache[key]

        instance = self._build(key, binding)
        if cache is not None:
            cache.setdefault(key, instance)
            return cache[key]
        return instance

    def try_resolve[T](self, key: type[T], default: T | None = None) -> T | None:
        """Resolve a service, returning ``default`` when it is unbound.

        Args:
            key: The type to resolve.
            default: Value returned when nothing is bound.

        Returns:
            The resolved service or ``default``. Use only where absence is a
            supported configuration; unbound dependencies should normally fail
            loudly at start-up.
        """
        if not self.has(key):
            return default
        return self.resolve(key)

    def has(self, key: ServiceKey) -> bool:
        """Return whether ``key`` is bound here or in an ancestor.

        Args:
            key: The type or name to test.

        Returns:
            ``True`` when the key can be resolved.
        """
        return self._owner_of(key) is not None

    def keys(self) -> tuple[ServiceKey, ...]:
        """Return every key visible from this container.

        Returns:
            Keys from this container and all ancestors, ordered by name for
            deterministic diagnostics.
        """
        seen: dict[str, ServiceKey] = {}
        container: Container | None = self
        while container is not None:
            for key in container._bindings:  # noqa: SLF001 - same class
                seen.setdefault(_key_name(key), key)
            container = container._parent  # noqa: SLF001 - same class
        return tuple(seen[name] for name in sorted(seen))

    def create_scope(self, name: str) -> Container:
        """Create a child container for scoped lifetimes.

        Args:
            name: Diagnostic name, typically the run or request identifier.

        Returns:
            A child container. It sees every binding registered here, resolves
            singletons from this container so they stay shared, and holds its
            own instances for :attr:`Lifetime.SCOPED` bindings.
        """
        return Container(parent=self, name=f"{self._name}/{name}")

    # -- internals ------------------------------------------------------------

    def _owner_of(self, key: ServiceKey) -> Container | None:
        """Return the nearest container holding a binding for ``key``.

        Args:
            key: The type or name to locate.

        Returns:
            The owning container, or ``None`` when unbound.
        """
        container: Container | None = self
        while container is not None:
            if key in container._bindings:  # noqa: SLF001 - same class
                return container
            container = container._parent  # noqa: SLF001 - same class
        return None

    def _cache_for(self, lifetime: Lifetime, owner: Container) -> dict[ServiceKey, Any] | None:
        """Return the instance cache a lifetime should use.

        Args:
            lifetime: The binding's lifetime.
            owner: The container holding the binding.

        Returns:
            The cache dict, or ``None`` for transient bindings which are never
            cached.
        """
        if lifetime is Lifetime.SINGLETON:
            return owner._instances
        if lifetime is Lifetime.SCOPED:
            return self._instances
        return None

    def _build(self, key: ServiceKey, binding: _Binding) -> Any:
        """Invoke a factory with cycle detection.

        Args:
            key: The key being resolved, used for the cycle path.
            binding: The binding to invoke.

        Returns:
            The constructed instance.

        Raises:
            DependencyResolutionError: On a resolution cycle, or when the
                factory itself raises.
        """
        stack: list[ServiceKey] = getattr(self._local, "stack", [])
        if key in stack:
            path = [_key_name(item) for item in [*stack, key]]
            message = "circular dependency"
            raise DependencyResolutionError(message, context={"path": path})

        stack.append(key)
        self._local.stack = stack
        try:
            return binding.factory(self)
        except DependencyResolutionError:
            raise
        except Exception as exc:
            message = "service factory failed"
            raise DependencyResolutionError(
                message,
                context={"key": _key_name(key), "reason": str(exc)},
                cause=exc,
            ) from exc
        finally:
            stack.pop()

    def _ensure_open(self, key: ServiceKey) -> None:
        """Raise if the container has been sealed.

        Args:
            key: The key being written, for the error context.

        Raises:
            ContainerError: If the container is sealed.
        """
        if self._sealed:
            message = "container is sealed"
            raise ContainerError(message, context={"key": _key_name(key)})

    def _reject_duplicate(self, key: ServiceKey) -> None:
        """Raise if ``key`` is already bound in this container.

        Args:
            key: The key being registered.

        Raises:
            ContainerError: If the key is already bound here. Shadowing a
                parent's binding in a child scope is allowed and intentional.
        """
        if key in self._bindings:
            message = "key already registered; use override() to replace it"
            raise ContainerError(message, context={"key": _key_name(key)})

    def __contains__(self, key: object) -> bool:
        """Return whether ``key`` is resolvable."""
        if isinstance(key, str | type):
            return self.has(key)
        return False

    def __iter__(self) -> Iterator[ServiceKey]:
        """Iterate every visible key."""
        return iter(self.keys())

    def __len__(self) -> int:
        """Return the number of visible bindings."""
        return len(self.keys())

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"Container(name={self._name!r}, bindings={len(self._bindings)}, sealed={self._sealed})"
        )
