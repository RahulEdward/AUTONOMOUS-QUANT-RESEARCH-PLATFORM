"""The engine's closed choices.

Every member of every enumeration here is a decision the engine would otherwise
have to make silently, and each one changes the result. They are enumerated
rather than left as booleans or strings so that a run's manifest can record
*which* rule produced its numbers, and so a reader of a result can tell whether
two runs are comparable.

The defaults are conservative throughout. Where a bar leaves the outcome
genuinely undetermined, the default assumes the worse of the two; where a
signal's timing is arguable, the default is the later, less favourable one. A
backtesting engine's optimistic default is indistinguishable from a bug that
makes strategies look good.
"""

from __future__ import annotations

import enum

__all__ = [
    "EndOfDataPolicy",
    "FillTiming",
    "IndicatorMode",
    "IntrabarPolicy",
    "RejectionReason",
]


class IntrabarPolicy(enum.StrEnum):
    """How to resolve a bar that could have hit both the stop and the target.

    An OHLC bar records four prices and no path. When a position's stop loss and
    take profit both lie inside ``[low, high]``, the bar is consistent with the
    stop having been hit first and with the target having been hit first, and
    those produce opposite trades. The engine does not guess: it applies the
    policy the request names, and records which one it applied.

    This is the single largest source of falsely profitable backtests. A
    resolution that silently prefers the target turns every ambiguous bar into a
    win, and ambiguous bars are common on any timeframe coarse enough to be
    worth trading.
    """

    WORST_CASE = "worst_case"
    """Assume the stop was hit first. The conservative default.

    A result produced under this policy is a lower bound on what the rule would
    have done, which is the only direction in which a backtest may safely err.
    """

    BEST_CASE = "best_case"
    """Assume the target was hit first.

    Offered so a study can *measure* the size of the ambiguity by running both
    and comparing. A run using this policy for any other purpose is reporting an
    upper bound, and its manifest says so.
    """

    BAR_DIRECTION = "bar_direction"
    """Infer an order from the bar's own direction.

    On an up bar (``close >= open``) assume the path ``open -> low -> high ->
    close``, so the low is reached first; on a down bar assume ``open -> high ->
    low -> close``. This is the usual heuristic and it is a heuristic: it is
    right about the *end* of the bar and asserts something about the middle that
    the data does not contain.
    """

    REJECT = "reject"
    """Refuse the bar and abort the run.

    Raises :class:`~aqrp.engine.errors.IntrabarAmbiguityError`. For studies where
    an ambiguous bar invalidates the result rather than costing it a few points -
    a rule whose entire edge lives inside the bar needs data with a path in it,
    not a policy.
    """

    @property
    def is_conservative(self) -> bool:
        """Return whether the policy resolves ambiguity against the position."""
        return self in {IntrabarPolicy.WORST_CASE, IntrabarPolicy.REJECT}


class FillTiming(enum.StrEnum):
    """When an order submitted by the strategy may first execute.

    The strategy is called after a bar has completed, so it has seen that bar's
    close. An order it issues in response cannot honestly execute at a price
    from inside the bar it has just read - that is the definitive same-bar
    look-ahead, and it is the reason a backtest and a live run disagree.
    """

    NEXT_BAR_OPEN = "next_bar_open"
    """Market orders fill at the next bar's open. The default, and the honest one.

    Resting orders - limit, stop, stop-limit - become live for the next bar and
    fill when its range reaches them.
    """

    SAME_BAR_CLOSE = "same_bar_close"
    """Market orders fill at the close of the bar the strategy just read.

    Legitimate for a market-on-close order actually routed before the auction,
    and look-ahead for anything else. Never the default; a run using it records
    the fact in its manifest, and the engine says so in the result's warnings.
    """

    @property
    def permits_same_bar(self) -> bool:
        """Return whether an order may execute within the bar that produced it."""
        return self is FillTiming.SAME_BAR_CLOSE


class EndOfDataPolicy(enum.StrEnum):
    """What happens to an open position when the series runs out."""

    CLOSE = "close"
    """Close at the final bar's close, with
    :attr:`~aqrp.domain.enums.ExitReason.BACKTEST_END`.

    The default. Every position becomes a trade, so trade statistics describe
    the whole run. The exit is marked forced, so a study can exclude it: a
    position closed because the file ended is not a strategy decision, and
    counting it as one flatters a rule that holds losers.
    """

    LEAVE_OPEN = "leave_open"
    """Leave the position open and report it.

    The equity curve still marks it to the final close. No trade is produced, so
    the trade count and the win rate describe closed round trips only, and the
    result carries the open exposure separately.
    """


class IndicatorMode(enum.StrEnum):
    """Where a strategy's indicator and feature values come from during replay.

    Both modes are safe. They differ in what makes them safe, and a run records
    which one it used because the two answer different objections.
    """

    PRECOMPUTED = "precomputed"
    """Compute the whole series once, expose it through the cursor.

    Fast - the vectorised path, once - and safe because the strategy reaches
    values through :class:`~aqrp.engine.view.SeriesView`, which refuses an index
    beyond the current bar. What it cannot prove by construction is that the
    *computation* did not look ahead; that is Module 011's truncation sweep,
    which every shipped feature and indicator already passes.
    """

    STREAMED = "streamed"
    """Recompute bar by bar from a bounded buffer.

    Three orders of magnitude slower, and safe for a reason that needs no
    argument about the computation: at bar *i* the values are produced from a
    buffer that contains only bars at or before *i*. Uses
    :class:`~aqrp.indicators.streaming.IndicatorStream`, whose exactness class
    per indicator is declared and tested
    (`ADR-0016 <../../../docs/adr/0016-the-incremental-path-is-a-bounded-replay.md>`_).
    """


class RejectionReason(enum.StrEnum):
    """Why an order was refused.

    A rejection is data, not a failure: it is recorded on the
    :class:`~aqrp.domain.orders.OrderResult` and counted in the result. A
    strategy that generates rejected orders is telling the researcher something,
    and an engine that quietly dropped them would be hiding it.
    """

    INSUFFICIENT_MARGIN = "insufficient_margin"
    """Free margin would not cover the position."""

    RISK_LIMIT = "risk_limit"
    """A configured risk control refused it."""

    ZERO_QUANTITY = "zero_quantity"
    """Position sizing produced nothing to trade."""

    BELOW_MINIMUM_SIZE = "below_minimum_size"
    """Smaller than the instrument's minimum tradeable size."""

    NO_POSITION = "no_position"
    """A closing order arrived with nothing to close."""

    REDUCE_ONLY_WOULD_INCREASE = "reduce_only_would_increase"
    """A reduce-only order would have opened or added to exposure."""

    NO_MARKET_DATA = "no_market_data"
    """The symbol has no bar at this instant - it is not trading."""

    UNTRADEABLE_BAR = "untradeable_bar"
    """The bar cannot support a fill: no volume, or a non-finite price."""

    INSUFFICIENT_LIQUIDITY = "insufficient_liquidity"
    """The bar could not absorb the order under the liquidity model in force.

    Distinct from :attr:`UNTRADEABLE_BAR`, which says the bar is unusable at any
    size. This says the bar was fine and the *order* was too large for it - a
    fill-or-kill that no single bar could absorb, a size past a declared
    threshold, a participation cap that left nothing. Added for Module 014's
    liquidity models
    (`ADR-0019 <../../../docs/adr/0019-module-014-extends-two-module-013-seams.md>`_);
    the engine itself never produces it, and a ledger that tallied it as a
    generic cancellation would hide the most common reason a large order in a
    thin market does not trade."""

    EXPIRED = "expired"
    """The order's time in force elapsed before it filled."""

    CANCELLED = "cancelled"
    """Cancelled by the strategy, or superseded by a position closing."""

    ENGINE_SHUTDOWN = "engine_shutdown"
    """Still working when the series ended."""
