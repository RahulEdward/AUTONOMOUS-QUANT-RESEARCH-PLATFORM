"""What the lifecycle hooks are told, as values rather than as arguments.

Two records, and both exist for the same reason: a hook that received five loose
arguments would grow a sixth, and every rule implementing it would break. A
frozen value can gain a defaulted field without touching a single strategy.

Neither record carries anything a rule could act *through*. A
:class:`PositionUpdate` describes exposure that has already moved; a
:class:`SessionEvent` describes a boundary Module 008 has already crossed.
Everything a rule wants to do about either goes back through
:meth:`~aqrp.strategies.context.DecisionContext.emit`, where sizing, risk and
execution all still apply.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.domain.positions import Position
    from aqrp.engine.orders import Fill

__all__ = ["PositionUpdate", "SessionEvent"]

#: Sizes closer together than this are the same size. Matches Module 013's own
#: flatness epsilon: a position the engine considers closed must not look open
#: to the rule that asked for it to be closed.
_EPSILON = 1e-9


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionUpdate:
    """How one instrument's exposure changed, and what changed it.

    Attributes:
        symbol: The instrument.
        timestamp: When, UTC.
        previous: The position before the fill, or ``None`` if flat.
        current: The position after the fill, or ``None`` if now flat.
        fill: The leg that moved it, when a fill was the cause.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.domain.positions import Position
        >>> opened = Position(
        ...     symbol="X",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     average_entry_price=100.0,
        ...     opened_at=datetime(2026, 1, 1, tzinfo=UTC),
        ... )
        >>> update = PositionUpdate(
        ...     symbol="X",
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     previous=None,
        ...     current=opened,
        ... )
        >>> update.was_opened, update.was_closed, update.quantity_change
        (True, False, 2.0)
    """

    symbol: str
    timestamp: datetime
    previous: Position | None = None
    current: Position | None = None
    fill: Fill | None = None

    @property
    def previous_quantity(self) -> float:
        """Return the signed size held before, ``0.0`` when flat."""
        return self.previous.signed_quantity if self.previous is not None else 0.0

    @property
    def current_quantity(self) -> float:
        """Return the signed size held after, ``0.0`` when flat."""
        return self.current.signed_quantity if self.current is not None else 0.0

    @property
    def quantity_change(self) -> float:
        """Return the signed change in size."""
        return self.current_quantity - self.previous_quantity

    @property
    def was_opened(self) -> bool:
        """Return whether exposure appeared where there was none."""
        return abs(self.previous_quantity) <= _EPSILON and abs(self.current_quantity) > _EPSILON

    @property
    def was_closed(self) -> bool:
        """Return whether exposure disappeared entirely."""
        return abs(self.previous_quantity) > _EPSILON and abs(self.current_quantity) <= _EPSILON

    @property
    def was_reversed(self) -> bool:
        """Return whether the exposure changed direction without going flat.

        Reported separately from an open and a close because a reversal is a
        single decision that produced a completed trade *and* a new position,
        and a rule that treated it as two would double-count its entries.
        """
        previous, current = self.previous_quantity, self.current_quantity
        return (
            abs(previous) > _EPSILON and abs(current) > _EPSILON and (previous > 0) != (current > 0)
        )

    @property
    def was_increased(self) -> bool:
        """Return whether exposure grew in the direction it already had."""
        previous, current = self.previous_quantity, self.current_quantity
        if abs(previous) <= _EPSILON or (previous > 0) != (current > 0):
            return False
        return abs(current) > abs(previous) + _EPSILON

    @property
    def was_reduced(self) -> bool:
        """Return whether exposure shrank without disappearing."""
        previous, current = self.previous_quantity, self.current_quantity
        if abs(current) <= _EPSILON or (previous > 0) != (current > 0):
            return False
        return abs(current) < abs(previous) - _EPSILON

    def describe(self) -> dict[str, Any]:
        """Return the update as a JSON-ready mapping."""
        return {
            "symbol": self.symbol,
            "timestamp": self.timestamp.isoformat(),
            "previous_quantity": self.previous_quantity,
            "current_quantity": self.current_quantity,
            "opened": self.was_opened,
            "closed": self.was_closed,
            "reversed": self.was_reversed,
            "fill_id": None if self.fill is None else self.fill.order_id,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionEvent:
    """A change in which market sessions are open, as Module 008 reports it.

    Attributes:
        timestamp: The bar the change was observed on, UTC.
        label: The session label now in force, as
            :meth:`~aqrp.sessions.engine.SessionEngine.label` returns it.
        previous: The label in force on the previous bar, ``""`` on the first.
        opened: Sessions that were not active on the previous bar and are now.
        closed: Sessions that were active on the previous bar and are not now.
        is_open: Whether a tradable window contains this instant.
        is_weekend: Whether the reference calendar calls this day a weekend.
        is_holiday: Whether the reference calendar calls it a holiday.
        is_half_day: Whether the reference calendar calls it a half day.

    Every flag is Module 008's answer, copied rather than recomputed. This
    module owns no calendar, no holiday rule and no timezone policy, and a
    second implementation of any of them is the failure Module 008 exists to
    prevent.

    Example:
        >>> from datetime import UTC, datetime
        >>> event = SessionEvent(
        ...     timestamp=datetime(2026, 1, 5, 8, tzinfo=UTC),
        ...     label="london",
        ...     previous="asia",
        ...     opened=("london",),
        ...     closed=("asia",),
        ...     is_open=True,
        ... )
        >>> event.is_boundary, event.is_tradeable
        (True, True)
    """

    timestamp: datetime
    label: str
    previous: str = ""
    opened: tuple[str, ...] = ()
    closed: tuple[str, ...] = ()
    is_open: bool = False
    is_weekend: bool = False
    is_holiday: bool = False
    is_half_day: bool = False

    @property
    def is_boundary(self) -> bool:
        """Return whether anything opened or closed at this bar."""
        return bool(self.opened or self.closed)

    @property
    def is_tradeable(self) -> bool:
        """Return whether the market is open and the day is a trading day."""
        return self.is_open and not self.is_weekend and not self.is_holiday

    def describe(self) -> dict[str, Any]:
        """Return the event as a JSON-ready mapping."""
        return {
            "timestamp": self.timestamp.isoformat(),
            "label": self.label,
            "previous": self.previous,
            "opened": list(self.opened),
            "closed": list(self.closed),
            "is_open": self.is_open,
            "is_weekend": self.is_weekend,
            "is_holiday": self.is_holiday,
            "is_half_day": self.is_half_day,
        }
