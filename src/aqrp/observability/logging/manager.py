"""Logger manager and factory.

:mod:`aqrp.observability.logging.setup` owns the *topology* - which sinks exist
and what reaches them. This module owns the *policy* applied to individual
loggers afterwards: per-logger levels, sampling on a hot component, a
temporarily raised level while reproducing a bug, and the ability to put all of
that back.

Two collaborators, deliberately separate:

:class:`LoggerFactory` produces loggers. It is injected, so a component asks for
a logger without importing a module-level function, and a test can hand it a
factory whose loggers write somewhere inspectable. This is what makes logging
testable without touching global state.

:class:`LoggerManager` applies and *remembers* policy. Every level it sets is
recorded, so :meth:`LoggerManager.reset` can restore what was there before -
which matters because :mod:`logging` has no such facility. Without it, a test
that raises a level leaks that level into every test that follows, and a
notebook accumulates overrides until nothing logs at all.

Both are safe to use from several threads: :mod:`logging` guards its own
structures, and this module guards its bookkeeping with a re-entrant lock.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from typing import TYPE_CHECKING, Any

from aqrp.core.constants import LOGGER_NAMESPACE
from aqrp.core.errors import ValidationError
from aqrp.observability.logging.adapters import BoundLogger, get_channel_logger, get_logger
from aqrp.observability.logging.filters import SamplingFilter
from aqrp.observability.logging.levels import LEVEL_NAMES, level_from_name

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = ["LoggerFactory", "LoggerManager", "default_factory", "default_manager"]


class LoggerFactory:
    """Creates loggers under the platform namespace.

    Injected wherever a component needs a logger. Depending on an injected
    factory rather than calling :func:`get_logger` directly is what lets a test
    substitute a capturing implementation, and lets a plugin host give a plugin
    a logger namespaced beneath its own name without the plugin cooperating.

    Args:
        namespace: Root the produced loggers hang from. Defaults to the
            platform namespace; a plugin host passes something below it.
        default_fields: Fields bound onto every logger produced by
            :meth:`bound`, such as the component or the host name.

    Example:
        >>> factory = LoggerFactory()
        >>> factory.get("optimization.engine").name
        'aqrp.optimization.engine'
        >>> scoped = LoggerFactory(namespace="aqrp.plugins.acme")
        >>> scoped.get("signals").name
        'aqrp.plugins.acme.signals'
    """

    __slots__ = ("_default_fields", "_namespace")

    def __init__(
        self,
        *,
        namespace: str = LOGGER_NAMESPACE,
        default_fields: Mapping[str, Any] | None = None,
    ) -> None:
        """Initialise the factory."""
        self._namespace = namespace
        self._default_fields = dict(default_fields or {})

    @property
    def namespace(self) -> str:
        """Return the namespace produced loggers hang from."""
        return self._namespace

    def get(self, name: str = "") -> logging.Logger:
        """Return a logger beneath the factory's namespace.

        Args:
            name: Component name, usually ``__name__``. A name already inside
                the namespace is returned unchanged, so passing ``__name__``
                from inside the platform does not produce
                ``aqrp.aqrp.something``.

        Returns:
            The logger.
        """
        if not name:
            return logging.getLogger(self._namespace)
        if name == self._namespace or name.startswith(f"{self._namespace}."):
            return logging.getLogger(name)
        if self._namespace == LOGGER_NAMESPACE:
            return get_logger(name)
        return logging.getLogger(f"{self._namespace}.{name}")

    def bound(self, name: str = "", **fields: Any) -> BoundLogger:
        """Return a logger carrying fixed structured fields.

        Args:
            name: Component name.
            **fields: Fields merged over the factory's defaults.

        Returns:
            The bound logger.

        Example:
            >>> factory = LoggerFactory(default_fields={"component": "engine"})
            >>> sorted(factory.bound("engine", fold=2).extra)
            ['component', 'fold']
        """
        return BoundLogger(self.get(name), {**self._default_fields, **fields})

    def channel(self, channel: str, name: str = "") -> logging.Logger:
        """Return a logger on one of the dedicated channels.

        Args:
            channel: Channel name - ``research``, ``experiment``,
                ``performance``, ``audit`` or ``database``.
            name: Optional component suffix.

        Returns:
            The channel logger.

        Raises:
            ValidationError: If the channel is not one the platform routes.
        """
        return get_channel_logger(channel, name)

    def with_fields(self, **fields: Any) -> LoggerFactory:
        """Return a factory whose bound loggers carry additional fields.

        Args:
            **fields: Fields merged over this factory's defaults.

        Returns:
            A new factory. The original is unchanged, so a shared factory
            cannot accumulate one caller's fields.
        """
        return LoggerFactory(
            namespace=self._namespace,
            default_fields={**self._default_fields, **fields},
        )


class LoggerManager:
    """Applies, records and reverses per-logger policy.

    The manager exists because :mod:`logging` is global and has no undo. Every
    change made through it is recorded against the logger's prior state, so
    :meth:`reset` returns the process to how it was configured - which is what
    makes a level override safe to use in a test, a notebook or a long-lived
    worker that reconfigures itself between jobs.

    Args:
        factory: Used to resolve names to loggers, so the manager honours the
            same namespacing rules as everything else.

    Example:
        >>> manager = LoggerManager()
        >>> manager.set_level("aqrp.example.manager", "WARNING")
        >>> logging.getLogger("aqrp.example.manager").level == logging.WARNING
        True
        >>> manager.reset()
        >>> logging.getLogger("aqrp.example.manager").level
        0
    """

    def __init__(self, factory: LoggerFactory | None = None) -> None:
        """Initialise the manager."""
        self._factory = factory or LoggerFactory()
        # Re-entrant because `temporary_level` calls `set_level` while holding
        # nothing, and a future policy method may want to compose the others.
        self._lock = threading.RLock()
        self._original_levels: dict[str, int] = {}
        self._filters: dict[str, list[logging.Filter]] = {}

    @property
    def factory(self) -> LoggerFactory:
        """Return the factory used to resolve logger names."""
        return self._factory

    def get(self, name: str = "") -> logging.Logger:
        """Return a logger, resolved through the factory.

        Args:
            name: Component name.

        Returns:
            The logger.
        """
        return self._factory.get(name)

    def set_level(self, name: str, level: int | str) -> None:
        """Set a logger's level, remembering what it was.

        Args:
            name: Logger name.
            level: A numeric level or one of the six accepted names.

        Raises:
            ValidationError: If a level name is not recognised.
        """
        resolved = self._resolve_level(level)
        logger = self._factory.get(name)
        with self._lock:
            # Recorded only on the first change: a second override must not
            # overwrite the true original with an already-overridden value.
            self._original_levels.setdefault(logger.name, logger.level)
            logger.setLevel(resolved)

    def set_levels(self, levels: Mapping[str, int | str]) -> None:
        """Apply several per-logger levels at once.

        The form configuration arrives in: a mapping of logger name to level,
        letting a deployment quieten one noisy component without changing the
        platform level.

        Args:
            levels: Logger name to level.

        Raises:
            ValidationError: If any level name is not recognised. Validated
                before anything is applied, so a typo in the last entry cannot
                leave the first half applied.
        """
        resolved = {name: self._resolve_level(level) for name, level in levels.items()}
        for name, level in resolved.items():
            self.set_level(name, level)

    @contextlib.contextmanager
    def temporary_level(self, name: str, level: int | str) -> Iterator[logging.Logger]:
        """Raise or lower a logger's level for the duration of a scope.

        Args:
            name: Logger name.
            level: The level to apply inside the scope.

        Yields:
            The logger.

        Raises:
            ValidationError: If the level name is not recognised.

        Example:
            >>> manager = LoggerManager()
            >>> with manager.temporary_level("aqrp.example.temp", "TRACE") as logger:
            ...     logger.level
            5
            >>> logging.getLogger("aqrp.example.temp").level
            0
        """
        resolved = self._resolve_level(level)
        logger = self._factory.get(name)
        previous = logger.level
        logger.setLevel(resolved)
        try:
            yield logger
        finally:
            logger.setLevel(previous)

    def sample(self, name: str, every: int) -> SamplingFilter:
        """Admit one record in ``every`` from a logger.

        For a component whose volume is a problem but whose silence would be
        worse - an optimiser inner loop, a tick handler.

        Args:
            name: Logger name.
            every: Sampling interval; ``1`` admits everything.

        Returns:
            The installed filter, so a caller can remove it directly.

        Raises:
            ValidationError: If ``every`` is not positive.
        """
        sampling_filter = SamplingFilter(every)
        self.add_filter(name, sampling_filter)
        return sampling_filter

    def add_filter(self, name: str, log_filter: logging.Filter) -> None:
        """Attach a filter to a logger, remembering it for :meth:`reset`.

        Args:
            name: Logger name.
            log_filter: The filter to attach.
        """
        logger = self._factory.get(name)
        with self._lock:
            logger.addFilter(log_filter)
            self._filters.setdefault(logger.name, []).append(log_filter)

    def levels(self) -> dict[str, str]:
        """Return the level of every logger this manager has changed.

        Returns:
            Logger name to level name, sorted. Reported by ``aqrp doctor`` so
            an operator can see which overrides are in force before concluding
            that a component is broken because it is silent.
        """
        with self._lock:
            names = sorted(self._original_levels)
        return {name: logging.getLevelName(logging.getLogger(name).level) for name in names}

    def reset(self) -> None:
        """Undo every level and filter this manager applied.

        Idempotent. Called between test cases and between jobs in a long-lived
        worker, where a leftover override would silence the next job's output
        with no indication why.
        """
        with self._lock:
            for name, level in self._original_levels.items():
                logging.getLogger(name).setLevel(level)
            self._original_levels.clear()

            for name, filters in self._filters.items():
                logger = logging.getLogger(name)
                for log_filter in filters:
                    logger.removeFilter(log_filter)
            self._filters.clear()

    @staticmethod
    def _resolve_level(level: int | str) -> int:
        """Resolve a level given as a name or a number.

        Args:
            level: A level name or numeric level.

        Returns:
            The numeric level.

        Raises:
            ValidationError: If a name is unrecognised, or a number falls
                outside the range :mod:`logging` treats as meaningful. A level
                of ``-5`` is accepted by ``setLevel`` and then behaves as
                ``NOTSET``, which is a silent misconfiguration.
        """
        if isinstance(level, str):
            return level_from_name(level)
        if not 0 <= level <= logging.CRITICAL:
            message = "log level out of range"
            raise ValidationError(
                message,
                context={
                    "level": level,
                    "range": [0, logging.CRITICAL],
                    "names": list(LEVEL_NAMES),
                },
            )
        return level


#: Process-wide default factory and manager.
#
# The composition root injects its own; these exist for code that legitimately
# has no injection point - module-level loggers, scripts, doctests - so that
# such code still goes through the same namespacing and policy rules instead of
# reaching for `logging.getLogger` and escaping them entirely.
_DEFAULT_FACTORY = LoggerFactory()
_DEFAULT_MANAGER = LoggerManager(_DEFAULT_FACTORY)


def default_factory() -> LoggerFactory:
    """Return the process-wide logger factory.

    Returns:
        The shared factory. Prefer an injected factory in anything that has a
        constructor; this is for code that genuinely does not.
    """
    return _DEFAULT_FACTORY


def default_manager() -> LoggerManager:
    """Return the process-wide logger manager.

    Returns:
        The shared manager, used by :func:`configure_logging` to apply the
        per-logger levels from configuration.
    """
    return _DEFAULT_MANAGER
