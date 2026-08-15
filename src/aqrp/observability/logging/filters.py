"""Log record filters.

Filters decide *whether* a record reaches a sink and *what* it carries when it
gets there. Two policies live here that would otherwise be scattered across the
handler set.

:class:`ChannelFilter` implements the platform's channel model. Research,
experiment and performance records are emitted through dedicated logger
namespaces and must land in their own files - and, equally importantly, must
not dilute the application log. A filter on the sink is used rather than
``propagate = False`` on the logger, because turning off propagation also robs
the record of the error sink, which must see everything.

:class:`SamplingFilter` bounds volume from hot loops. An optimiser evaluating a
million candidates cannot log each one, but logging none of them leaves the run
unobservable.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from aqrp.core.constants import LOGGER_NAMESPACE
from aqrp.core.errors import ValidationError
from aqrp.observability.logging.context import current_context

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["ChannelFilter", "ContextFilter", "SamplingFilter"]


class ContextFilter(logging.Filter):
    """Copies the ambient context onto each record as attributes.

    The formatters read the context directly, so this filter is not needed for
    them. It exists for *third-party* handlers - a syslog handler, a shipping
    agent's handler - which know nothing about the platform's context and can
    only read record attributes.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Attach context values to the record.

        Args:
            record: The record being emitted.

        Returns:
            ``True`` always; this filter enriches rather than excludes.
            Existing record attributes are never overwritten, because an
            explicit ``extra=`` at the call site is more specific than an
            ambient binding.
        """
        for key, value in current_context().items():
            if not hasattr(record, key):
                setattr(record, key, value)
        return True


class ChannelFilter(logging.Filter):
    """Admits or rejects records by platform channel.

    A channel is the first segment below the platform namespace:
    ``aqrp.research.momentum`` is on the ``research`` channel, ``aqrp.config``
    is on the ``config`` channel and is treated as application output.
    """

    def __init__(self, channels: Iterable[str], *, exclude: bool = False) -> None:
        """Initialise the filter.

        Args:
            channels: Channel names this filter concerns itself with.
            exclude: When ``False`` (the default) only the named channels are
                admitted - the behaviour a dedicated channel file needs. When
                ``True`` the named channels are rejected and everything else
                admitted - the behaviour the application log needs so that
                research output does not appear twice.
        """
        super().__init__()
        self._channels = frozenset(channels)
        self._exclude = exclude

    def filter(self, record: logging.LogRecord) -> bool:
        """Decide whether the record belongs on this sink.

        Args:
            record: The record being emitted.

        Returns:
            ``True`` when the record should be handled.
        """
        return (self._channel_of(record.name) in self._channels) is not self._exclude

    @staticmethod
    def _channel_of(logger_name: str) -> str:
        """Return the channel a logger name belongs to.

        Args:
            logger_name: The full logger name.

        Returns:
            The channel segment, or an empty string for loggers outside the
            platform namespace.
        """
        prefix = f"{LOGGER_NAMESPACE}."
        if not logger_name.startswith(prefix):
            return ""
        return logger_name[len(prefix) :].split(".", maxsplit=1)[0]


class SamplingFilter(logging.Filter):
    """Admits every Nth record, and always admits warnings and above.

    Sampling is applied per logger name so that a noisy loop in one component
    cannot consume another component's budget.
    """

    def __init__(self, every: int, *, floor_level: int = logging.WARNING) -> None:
        """Initialise the filter.

        Args:
            every: Admit one record in this many. ``1`` admits everything.
            floor_level: Records at or above this level bypass sampling
                entirely. Dropping one warning in a hundred would make the
                platform unreliable as a diagnostic instrument, and warnings
                are never the volume problem.

        Raises:
            ValidationError: If ``every`` is not positive.
        """
        super().__init__()
        if every < 1:
            message = "sampling interval must be at least 1"
            raise ValidationError(message, context={"every": every})
        self._every = every
        self._floor = floor_level
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def filter(self, record: logging.LogRecord) -> bool:
        """Decide whether this record is in the admitted sample.

        Args:
            record: The record being emitted.

        Returns:
            ``True`` when the record should be handled.
        """
        if record.levelno >= self._floor or self._every == 1:
            return True
        with self._lock:
            count = self._counts.get(record.name, 0)
            self._counts[record.name] = count + 1
        return count % self._every == 0
