"""The portfolio engine's closed choices.

Every member here is a decision that would otherwise be made silently, and each
one changes what a risk engine permits. They are enumerated so a decision's
audit record can name the policy that produced it, and so two portfolios can be
told apart by their configuration rather than by their behaviour.

The defaults are conservative throughout, in the same direction Module 013's
are: where a portfolio's state is genuinely unknown the default refuses to
increase risk, and where a rule could be read two ways the default is the
reading that permits less.
"""

from __future__ import annotations

import enum

__all__ = [
    "DayBoundary",
    "MissingRatePolicy",
    "OrderDirection",
    "PositionModel",
    "RiskState",
    "RuleSeverity",
]


class PositionModel(enum.StrEnum):
    """How simultaneous trades in one instrument are held.

    The two models are not interchangeable and mixing them is the bug this
    enumeration exists to prevent: a book that nets some instruments and hedges
    others reports an exposure that is neither, and every risk figure computed
    from it is wrong by an amount nobody can state.
    """

    NETTING = "netting"
    """One net position per instrument. The default.

    A buy and a sell in the same instrument modify one position; an order larger
    than an opposing position closes it and opens the remainder in the new
    direction. This is the model
    :class:`~aqrp.engine.positions.PositionBook` implements and the one
    :class:`~aqrp.domain.portfolio.Portfolio` accepts - it refuses to hold two
    records for one symbol, because a netted portfolio that did would
    double-count the instrument in every risk calculation.
    """

    HEDGING = "hedging"
    """Independent legs may coexist in one instrument, on either side.

    What a retail FX venue offers and what some strategies are specified in. It
    is a genuinely different accounting: two opposing legs have a net exposure
    of zero and a gross exposure of two, they pay two spreads rather than none,
    and closing one of them realises profit while the other still runs.

    Closing without naming a leg closes in **first-in, first-out** order, which
    is stated rather than inferred because LIFO produces different realised
    profit from the same fills.
    """


class OrderDirection(enum.StrEnum):
    """What an order does to the portfolio's risk.

    The classification a halt depends on. A portfolio that stopped every order
    when it halted would trap the positions that caused the halt, which is the
    opposite of what a circuit breaker is for.
    """

    INCREASING = "increasing"
    """Opens a position, adds to one, or reverses past flat."""

    NEUTRAL = "neutral"
    """Changes no exposure - a zero-quantity order, or one in a flat instrument
    with nothing to reduce."""

    REDUCING = "reducing"
    """Reduces or closes an existing position without crossing through flat."""

    @property
    def increases_risk(self) -> bool:
        """Return whether the order adds exposure."""
        return self is OrderDirection.INCREASING


class RiskState(enum.StrEnum):
    """What the portfolio currently permits.

    Ordered from least to most restrictive, and the ordering is meaningful:
    :attr:`rank` exists because :class:`enum.StrEnum` compares lexically, which
    would place ``halted`` below ``normal``.
    """

    NORMAL = "normal"
    """Every order is evaluated on its own merits."""

    WARNING = "warning"
    """A soft threshold has been crossed. Nothing is refused for the state
    alone; the state is recorded so a study can see how long the portfolio spent
    near its limits, which an equity curve does not show."""

    RESTRICTED = "restricted"
    """A portfolio-level limit is breached. Risk-increasing orders are refused;
    reducing and neutral orders proceed."""

    HALTED = "halted"
    """A loss limit is breached - the daily loss or the drawdown. Only
    risk-reducing orders proceed, and only while
    :attr:`~aqrp.portfolio.config.RiskLimits.allow_reducing_when_halted` is set.

    A halt never *closes* anything. Liquidating on a threshold is a strategy
    decision and belongs to the strategy; what the portfolio owns is the refusal
    to add."""

    @property
    def rank(self) -> int:
        """Return an ordinal, ``0`` normal to ``3`` halted."""
        return _STATE_ORDER[self]

    @property
    def blocks_increases(self) -> bool:
        """Return whether risk-increasing orders are refused in this state."""
        return self in {RiskState.RESTRICTED, RiskState.HALTED}

    def permits(self, direction: OrderDirection, *, reducing_when_halted: bool = True) -> bool:
        """Return whether an order of a given direction may proceed.

        Args:
            direction: What the order does to risk.
            reducing_when_halted: Whether a halted portfolio still allows
                protective exits. Configured on the limits; passed here so this
                function stays the single place the rule is written.

        Returns:
            Whether the state itself allows the order. Individual limits are
            evaluated separately - a state that permits an order has not
            approved it.

        Example:
            >>> RiskState.HALTED.permits(OrderDirection.REDUCING)
            True
            >>> RiskState.HALTED.permits(OrderDirection.INCREASING)
            False
            >>> RiskState.RESTRICTED.permits(OrderDirection.NEUTRAL)
            True
        """
        if direction is OrderDirection.INCREASING:
            return not self.blocks_increases
        if self is RiskState.HALTED:
            return direction is OrderDirection.REDUCING and reducing_when_halted
        return True


class RuleSeverity(enum.StrEnum):
    """What breaching a rule does to the portfolio's state."""

    RESTRICT = "restrict"
    """Refuses the order and, while it remains breached, restricts the
    portfolio. Exposure, leverage, concentration and position-count limits."""

    HALT = "halt"
    """Refuses the order and halts the portfolio. The loss limits - daily loss
    and drawdown - because a portfolio past either of them has a problem that
    the next order cannot fix."""

    @property
    def state(self) -> RiskState:
        """Return the state a breach of this severity produces."""
        return RiskState.HALTED if self is RuleSeverity.HALT else RiskState.RESTRICTED


class DayBoundary(enum.StrEnum):
    """Where one trading day ends and the next begins.

    The platform already made this decision once, for a day order's lifetime,
    and states it in ``docs/BACKTEST.md``: the day is the **UTC calendar day**.
    A venue's trading day is a session concept that Module 008 owns, and
    adopting one here would make a daily loss limit depend on which calendar a
    caller happened to attach. This enumeration exists so a portfolio that needs
    a different boundary declares one rather than the engine guessing.
    """

    UTC_CALENDAR = "utc_calendar"
    """Midnight to midnight, UTC. The default, and the platform's convention."""

    UTC_OFFSET = "utc_offset"
    """Midnight to midnight, shifted by a fixed offset from UTC.

    Expressed as a fixed offset rather than a timezone deliberately: a named
    zone carries daylight-saving transitions, and a daily loss limit whose
    window silently lengthened by an hour twice a year is a limit that cannot be
    audited. A study needing a session-aligned day computes the boundary itself
    and supplies the timestamps.
    """


class MissingRatePolicy(enum.StrEnum):
    """What to do when a position cannot be valued in the account currency.

    No member invents a rate. The choice is between reporting the shortfall and
    refusing to continue, and both are defensible - which is why it is
    configured rather than assumed.
    """

    REPORT = "report"
    """Report the instrument as unvaluable and exclude it from the converted
    totals. The default.

    The snapshot names every affected symbol, and the risk engine treats an
    unvaluable book as one that may not take on more risk: a limit checked
    against a total that is missing a position is not a limit. A study can see
    exactly how much of its book is affected, which a raised exception does not
    show.
    """

    REJECT = "reject"
    """Raise :class:`~aqrp.portfolio.errors.ValuationUnavailableError`.

    For a study where an unvaluable position invalidates the result rather than
    degrading it.
    """

    ASSUME_PARITY = "assume_parity"
    """Convert at ``1.0`` and record that it was assumed.

    Correct only when the caller knows the currencies are pegged, and wrong the
    rest of the time. It is offered because the alternative is callers
    pre-converting their own prices and losing the record that they did; every
    snapshot produced under it says so, and the risk decisions it feeds carry
    the same flag.
    """


_STATE_ORDER: dict[RiskState, int] = {
    RiskState.NORMAL: 0,
    RiskState.WARNING: 1,
    RiskState.RESTRICTED: 2,
    RiskState.HALTED: 3,
}
