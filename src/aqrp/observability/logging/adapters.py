"""Logger acquisition.

Every logger in the platform is obtained through :func:`get_logger`, which
guarantees the name sits under the ``aqrp`` namespace. That single guarantee is
what makes the channel model, the level policy and the "platform records never
propagate to the root logger" rule enforceable at all - a logger created with a
bare ``logging.getLogger(__name__)`` in a module outside the namespace would
silently bypass every one of them.

:func:`get_channel_logger` returns a logger on one of the dedicated channels,
whose records are routed to their own sink.

:class:`BoundLogger` attaches structured fields to every call, for the common
case where a component logs the same identifiers repeatedly.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from aqrp.core.constants import (
    LOG_CHANNEL_AUDIT,
    LOG_CHANNEL_DATABASE,
    LOG_CHANNEL_EXPERIMENT,
    LOG_CHANNEL_PERFORMANCE,
    LOG_CHANNEL_RESEARCH,
    LOGGER_NAMESPACE,
)
from aqrp.core.errors import ValidationError
from aqrp.observability.logging.levels import TRACE

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping

__all__ = [
    "BoundLogger",
    "get_audit_logger",
    "get_channel_logger",
    "get_database_logger",
    "get_error_logger",
    "get_experiment_logger",
    "get_logger",
    "get_performance_logger",
    "get_research_logger",
]

_VALID_CHANNELS: frozenset[str] = frozenset(
    {
        LOG_CHANNEL_RESEARCH,
        LOG_CHANNEL_EXPERIMENT,
        LOG_CHANNEL_PERFORMANCE,
        LOG_CHANNEL_AUDIT,
        LOG_CHANNEL_DATABASE,
    }
)


def get_logger(name: str) -> logging.Logger:
    """Return a logger inside the platform namespace.

    Args:
        name: Usually ``__name__``. A name already inside the namespace is used
            unchanged; anything else is prefixed, so a plugin living outside
            the ``aqrp`` package still logs through platform sinks.

    Returns:
        The logger.

    Example:
        >>> get_logger("aqrp.optimization.engine").name
        'aqrp.optimization.engine'
        >>> get_logger("acme_plugin.signals").name
        'aqrp.acme_plugin.signals'
    """
    if name == LOGGER_NAMESPACE or name.startswith(f"{LOGGER_NAMESPACE}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{LOGGER_NAMESPACE}.{name}")


def get_channel_logger(channel: str, name: str = "") -> logging.Logger:
    """Return a logger on one of the dedicated channels.

    Args:
        channel: One of ``research``, ``experiment``, ``performance``,
            ``audit``.
        name: Optional component suffix, for example ``momentum``.

    Returns:
        The channel logger.

    Raises:
        ValidationError: If the channel is not one of the dedicated ones.
            Silently accepting an unknown channel would send its records to the
            application log, where the caller would never look for them.
    """
    if channel not in _VALID_CHANNELS:
        message = "unknown log channel"
        raise ValidationError(
            message, context={"channel": channel, "valid": sorted(_VALID_CHANNELS)}
        )
    suffix = f".{name}" if name else ""
    return logging.getLogger(f"{LOGGER_NAMESPACE}.{channel}{suffix}")


def get_research_logger(name: str = "") -> logging.Logger:
    """Return a logger on the research channel.

    The research channel carries the *narrative* of a study: what was
    hypothesised, what was tried, what was rejected and why. It is written to
    be read back after the run, so its records should be statements about the
    research, not about the software.

    Args:
        name: Optional component suffix.

    Returns:
        The research channel logger.
    """
    return get_channel_logger(LOG_CHANNEL_RESEARCH, name)


def get_experiment_logger(name: str = "") -> logging.Logger:
    """Return a logger on the experiment channel.

    Carries experiment lifecycle records - started, checkpointed, completed,
    failed - joined to stored results by the run identifier.

    Args:
        name: Optional component suffix.

    Returns:
        The experiment channel logger.
    """
    return get_channel_logger(LOG_CHANNEL_EXPERIMENT, name)


def get_performance_logger(name: str = "") -> logging.Logger:
    """Return a logger on the performance channel.

    Carries timing and throughput samples, kept apart from prose so they can be
    aggregated without parsing.

    Args:
        name: Optional component suffix.

    Returns:
        The performance channel logger.
    """
    return get_channel_logger(LOG_CHANNEL_PERFORMANCE, name)


def get_audit_logger(name: str = "") -> logging.Logger:
    """Return a logger on the audit channel.

    Carries records of consequential actions: configuration applied, plugin
    loaded, artefact published. Audit records state what happened, never what
    the software was thinking.

    Args:
        name: Optional component suffix.

    Returns:
        The audit channel logger.
    """
    return get_channel_logger(LOG_CHANNEL_AUDIT, name)


def get_database_logger(name: str = "") -> logging.Logger:
    """Return a logger on the database channel.

    Carries statements, transaction boundaries, migration steps and pool
    events. It has its own channel for two reasons: it is read only while
    diagnosing a database problem, and at ``TRACE`` - where each statement is
    recorded - it produces more volume than the rest of the platform combined.
    Mixed into the application log it would push the research narrative out of
    every rotation window.

    Args:
        name: Optional component suffix, for example ``trades``.

    Returns:
        The database channel logger.
    """
    return get_channel_logger(LOG_CHANNEL_DATABASE, name)


def get_error_logger(name: str = "") -> logging.Logger:
    """Return a logger for failures that are handled rather than raised.

    Not a separate channel: the error *file* already receives ``ERROR`` and
    above from every channel, so a dedicated error channel would only make
    failures harder to attribute to the component that produced them. What this
    adds is a naming convention - ``aqrp.<component>.errors`` - that makes
    "everything this component gave up on" a one-line query.

    Args:
        name: The component whose failures are being recorded.

    Returns:
        The logger.

    Example:
        >>> get_error_logger("execution").name
        'aqrp.execution.errors'
    """
    suffix = f"{name}.errors" if name else "errors"
    return get_logger(suffix)


class BoundLogger(logging.LoggerAdapter):  # type: ignore[type-arg]
    """A logger carrying fixed structured fields.

    Use this when a component logs the same identifiers repeatedly - a strategy
    name, a fold index, a symbol. Bound fields are merged into ``extra`` on
    every call, so they reach the JSON sink as structured data rather than
    being interpolated into the message.

    Prefer :func:`~aqrp.observability.logging.context.bind_context` for values
    that should follow the *call stack* (a run identifier). Use a bound logger
    for values that belong to the *object* doing the logging.

    Example:
        >>> logger = BoundLogger(get_logger("aqrp.strategies"), {"strategy": "momentum"})
        >>> child = logger.bind(symbol="EURUSD")
        >>> sorted(child.extra)
        ['strategy', 'symbol']
    """

    def __init__(self, logger: logging.Logger, fields: Mapping[str, Any]) -> None:
        """Initialise the adapter.

        Args:
            logger: The underlying logger.
            fields: Fields attached to every record.
        """
        super().__init__(logger, dict(fields))

    def bind(self, **fields: Any) -> BoundLogger:
        """Return a new adapter with additional fields.

        Args:
            **fields: Fields to add; existing keys are overwritten.

        Returns:
            A new adapter. The original is unchanged, so a shared logger cannot
            accumulate a caller's fields.
        """
        merged = {**(self.extra or {}), **fields}
        return BoundLogger(self.logger, merged)

    def trace(self, msg: str, *args: Any, **kwargs: Any) -> None:
        """Emit a record at the platform's ``TRACE`` level.

        :class:`logging.LoggerAdapter` has ``debug`` through ``critical`` but
        nothing below, and ``TRACE`` is where per-bar and per-trial detail
        belongs.

        Args:
            msg: The log message, with ``%``-style placeholders.
            *args: Interpolation arguments.
            **kwargs: Passed through to :meth:`logging.LoggerAdapter.log`.
        """
        if self.isEnabledFor(TRACE):
            self.log(TRACE, msg, *args, **kwargs)

    def process(
        self,
        msg: Any,
        kwargs: MutableMapping[str, Any],
    ) -> tuple[Any, MutableMapping[str, Any]]:
        """Merge the bound fields into the record's ``extra``.

        Args:
            msg: The log message.
            kwargs: Keyword arguments passed to the logging call.

        Returns:
            The message and the augmented keyword arguments. Call-site
            ``extra`` wins over bound fields, since it is the more specific
            statement.
        """
        kwargs["extra"] = {**(self.extra or {}), **kwargs.get("extra", {})}
        return msg, kwargs
