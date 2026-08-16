"""Session awareness, taken entirely from Module 008.

A rule whose logic depends on the trading day needs to know when the day
changed. That question - when is a market open, in whose clock, and what part of
the day is this bar in - is Module 008's whole subject, with thirteen venue
calendars, seven session kinds, holiday rules resolved from rules rather than
tables, and stated policies for the two ill-defined local times a daylight-saving
transition produces.

**This module answers none of it.** :class:`SessionTracker` holds a
:class:`~aqrp.sessions.engine.SessionEngine`, asks it for the state at each bar,
and reports the *difference* from the previous bar. There is no calendar here,
no holiday list, no timezone arithmetic and no notion of a weekend; every flag on
the :class:`~aqrp.strategies.events.SessionEvent` is copied from Module 008's
answer. A second session implementation is precisely the failure Module 008
exists to prevent, and an architecture test reads this package's source to
confirm there is not one.

**Tracking is opt-in and it costs.** A strategy that declares no session calendar
gets no tracker and pays nothing, which is why the default path over a
million-bar series is unaffected. A strategy that declares one pays one
:meth:`~aqrp.sessions.engine.SessionEngine.state` call per bar, which is
measured in the benchmark suite and stated in the documentation rather than
discovered.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.domain.enums import AssetClass
from aqrp.sessions.engine import SessionEngine
from aqrp.strategies.errors import StrategyDefinitionError
from aqrp.strategies.events import SessionEvent

if TYPE_CHECKING:
    from datetime import datetime

__all__ = ["SessionTracker"]


class SessionTracker:
    """Reports when Module 008 says the set of open sessions has changed.

    Example:
        >>> from datetime import UTC, datetime
        >>> tracker = SessionTracker.for_calendar("fx")
        >>> first = tracker.observe(datetime(2026, 1, 5, 9, tzinfo=UTC))
        >>> first is not None and first.is_boundary
        True
        >>> tracker.observe(datetime(2026, 1, 5, 9, 1, tzinfo=UTC)) is None
        True
    """

    __slots__ = ("_active", "_engine", "_label")

    def __init__(self, engine: SessionEngine) -> None:
        """Track the sessions one engine knows about.

        Args:
            engine: The Module 008 engine, already built for a venue or an
                asset class.
        """
        self._engine = engine
        self._active: frozenset[str] = frozenset()
        self._label = ""

    @classmethod
    def for_calendar(cls, calendar: str, exchange: str | None = None) -> SessionTracker:
        """Build a tracker from the name a strategy declared.

        Args:
            calendar: A :class:`~aqrp.domain.enums.AssetClass` value - ``fx``,
                ``equity``, ``crypto``, ``future`` and the rest - naming which
                catalogue applies.
            exchange: The venue code, required for every exchange-traded class.

        Returns:
            The tracker.

        Raises:
            StrategyDefinitionError: If the name is not an asset class, or the
                class needs a venue and none was given. Refused at construction
                rather than on the first bar: a strategy that declared a
                calendar nobody can build is unrunnable, and it should say so
                before any work happens.

        Example:
            >>> SessionTracker.for_calendar("nonsense")
            Traceback (most recent call last):
                ...
            aqrp.strategies.errors.StrategyDefinitionError: a strategy declared a session ...
        """
        try:
            asset_class = AssetClass(calendar)
        except ValueError as exc:
            message = "a strategy declared a session calendar that is not an asset class"
            raise StrategyDefinitionError(
                message,
                context={
                    "calendar": calendar,
                    "permitted": [member.value for member in AssetClass],
                },
                cause=exc,
            ) from exc
        try:
            engine = SessionEngine.for_asset_class(asset_class, exchange)
        except Exception as exc:
            message = "a strategy declared a session calendar the platform cannot build"
            raise StrategyDefinitionError(
                message,
                context={
                    "calendar": calendar,
                    "exchange": exchange,
                    "error": f"{type(exc).__name__}: {exc}",
                },
                cause=exc,
            ) from exc
        return cls(engine)

    @property
    def engine(self) -> SessionEngine:
        """Return the Module 008 engine every answer comes from."""
        return self._engine

    @property
    def label(self) -> str:
        """Return the session label observed at the last bar."""
        return self._label

    @property
    def active(self) -> tuple[str, ...]:
        """Return the sessions active at the last bar, sorted."""
        return tuple(sorted(self._active))

    def adopt(self, label: str, active: tuple[str, ...]) -> None:
        """Take up a position a snapshot recorded, without observing a bar.

        Args:
            label: The session label in force when the snapshot was taken.
            active: The sessions active then.

        A tracker restored empty would report a boundary on the first bar after
        a resume that the continuous run never saw, and a session-aware rule
        would then take a decision the continuous run did not.
        """
        self._label = label
        self._active = frozenset(active)

    def observe(self, moment: datetime) -> SessionEvent | None:
        """Return the change at this instant, or ``None`` if nothing changed.

        Args:
            moment: The bar's instant; must be timezone-aware.

        Returns:
            A :class:`~aqrp.strategies.events.SessionEvent` when the set of
            active sessions differs from the previous bar's, and ``None``
            otherwise. ``None`` rather than an unchanged event, so a rule's
            ``on_session`` hook fires at boundaries rather than on every bar -
            which is what a boundary hook is for, and what keeps a
            million-bar session-aware run from making a million hook calls.

        Raises:
            ValidationError: If the instant is naive. Module 008 refuses one,
                and this module does not soften that: a session boundary
                computed from a naive timestamp is a boundary in an unknown
                clock.
        """
        state = self._engine.state(moment)
        active = frozenset(state.names)
        if active == self._active and state.label == self._label:
            return None
        event = SessionEvent(
            timestamp=moment,
            label=state.label,
            previous=self._label,
            opened=tuple(sorted(active - self._active)),
            closed=tuple(sorted(self._active - active)),
            is_open=state.is_open,
            is_weekend=state.is_weekend,
            is_holiday=state.is_holiday,
            is_half_day=state.is_half_day,
        )
        self._active = active
        self._label = state.label
        return event

    def reset(self) -> None:
        """Forget what was observed, so the next bar reports a boundary.

        Called when a strategy is reset or restored: a tracker that remembered
        the previous run's last session would suppress the first boundary of
        the next one.
        """
        self._active = frozenset()
        self._label = ""

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"SessionTracker(label={self._label!r}, active={sorted(self._active)})"
