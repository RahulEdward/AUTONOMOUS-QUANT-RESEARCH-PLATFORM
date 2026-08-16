"""The strategy engine's closed choices.

Two enumerations, and both are closed for the same reason the rest of the
platform's are: a value that could be anything cannot be validated, cannot be
rendered in a table, and cannot be read back out of a stored record six months
later.

:class:`Signal` is what a rule *says*. :class:`SizingMethod` is part of what a
rule *asks for*. Neither is what the rule *gets* - that is decided by Module 015
and executed by Module 014, and the separation is the whole point of the
distinction between a signal and an order intent.
"""

from __future__ import annotations

import enum

from aqrp.domain.enums import Side

__all__ = ["Signal", "SizingMethod"]


class Signal(enum.StrEnum):
    """What a rule concluded about one instrument at one instant.

    Four of the five members are *targets* - the exposure the rule wants to hold
    from here on - and one, :attr:`EXIT`, is an *instruction*. The distinction is
    not decoration: an instruction is terminal for the bar it is issued on, so a
    rule cannot open a position and close it inside a single bar and produce a
    round trip that never existed at any tradeable price.

    Example:
        >>> Signal.LONG.side
        <Side.BUY: 'buy'>
        >>> Signal.FLAT.target_sign
        0
        >>> Signal.HOLD.is_actionable
        False
        >>> Signal.EXIT.is_terminal
        True
    """

    LONG = "long"
    """Target exposure is long."""

    SHORT = "short"
    """Target exposure is short."""

    FLAT = "flat"
    """Target exposure is zero. Closes what is open; does nothing when flat."""

    EXIT = "exit"
    """Close the open position now, and open nothing else on this bar.

    Distinct from :attr:`FLAT` in exactly one respect, and it is the respect
    that matters: this is an instruction rather than a target, so the translator
    stops after it. A rule that concluded ``EXIT`` and then ``LONG`` on the same
    bar gets the exit; the entry, if the rule still wants it, is available on the
    next bar at a price the rule has actually seen.
    """

    HOLD = "hold"
    """No conclusion. Nothing is requested and nothing changes."""

    @property
    def is_actionable(self) -> bool:
        """Return whether the signal can produce an order intent."""
        return self is not Signal.HOLD

    @property
    def is_directional(self) -> bool:
        """Return whether the signal names a direction to hold."""
        return self in {Signal.LONG, Signal.SHORT}

    @property
    def is_flattening(self) -> bool:
        """Return whether the signal asks for exposure to be removed."""
        return self in {Signal.FLAT, Signal.EXIT}

    @property
    def is_terminal(self) -> bool:
        """Return whether the signal ends the bar's translation.

        Only :attr:`EXIT` does. See its documentation for why.
        """
        return self is Signal.EXIT

    @property
    def side(self) -> Side | None:
        """Return the side that establishes this target, or ``None``.

        Returns:
            :attr:`~aqrp.domain.enums.Side.BUY` for :attr:`LONG`,
            :attr:`~aqrp.domain.enums.Side.SELL` for :attr:`SHORT`, and ``None``
            for every non-directional member - because the side that closes a
            position depends on the position, not on the signal.
        """
        if self is Signal.LONG:
            return Side.BUY
        if self is Signal.SHORT:
            return Side.SELL
        return None

    @property
    def target_sign(self) -> int | None:
        """Return the sign of the exposure the rule wants to hold.

        Returns:
            ``+1``, ``-1``, ``0``, or ``None`` for :attr:`HOLD`, which states no
            target at all. ``None`` rather than ``0``: "I want to be flat" and
            "I have nothing to say" are different conclusions, and a rule that
            conflated them would close a position every bar it had no opinion.
        """
        if self is Signal.LONG:
            return 1
        if self is Signal.SHORT:
            return -1
        if self is Signal.HOLD:
            return None
        return 0


class SizingMethod(enum.StrEnum):
    """How a rule wants its order sized.

    A *request*, never a decision. Module 015 owns sizing and risk; a strategy
    states the basis it was specified in, and the run's configured sizer and
    risk controls decide what actually reaches the book. A rule whose size were
    final could route around every limit, which is the failure the separation
    exists to prevent.

    Example:
        >>> SizingMethod.RISK_PER_TRADE.requires_stop
        True
        >>> SizingMethod.DEFERRED.requires_value
        False
    """

    FIXED_QUANTITY = "fixed_quantity"
    """A stated number of contracts or lots."""

    FIXED_NOTIONAL = "fixed_notional"
    """A stated currency value, converted at the price the rule saw."""

    PERCENT_EQUITY = "percent_equity"
    """A stated fraction of equity, deployed as notional rather than as margin."""

    RISK_PER_TRADE = "risk_per_trade"
    """A stated fraction of equity lost if the declared stop is reached."""

    DEFERRED = "deferred"
    """No instruction: whatever the run's configured sizer decides.

    The honest default for a rule whose author did not specify sizing. A
    framework that invented one instead would make the single largest
    determinant of a backtest's headline return a framework default.
    """

    @property
    def requires_value(self) -> bool:
        """Return whether the method needs a magnitude to mean anything."""
        return self is not SizingMethod.DEFERRED

    @property
    def requires_stop(self) -> bool:
        """Return whether the method is undefined without a stop loss.

        Only :attr:`RISK_PER_TRADE`. Without a stop the loss on a trade is
        unbounded, so there is no size that risks a stated fraction, and Module
        015 declines rather than inventing a distance.
        """
        return self is SizingMethod.RISK_PER_TRADE

    @property
    def is_fraction(self) -> bool:
        """Return whether the method's value must lie in ``(0, 1]``."""
        return self in {SizingMethod.PERCENT_EQUITY, SizingMethod.RISK_PER_TRADE}
