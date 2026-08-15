"""Module 014's closed choices.

Every member here is a decision that changes a fill, and each is enumerated
rather than left as a boolean or a string so that a run's manifest records
*which* rule produced its numbers. The defaults follow Module 013's convention
throughout: where the data leaves an outcome undetermined, the default assumes
the reading that is worse for the strategy. An execution layer whose optimistic
setting is the default is indistinguishable from one with a sign error.
"""

from __future__ import annotations

import enum

__all__ = [
    "ExecutionReason",
    "FeeKind",
    "GapPolicy",
    "LiquidityFallback",
    "RemainderPolicy",
]


class GapPolicy(enum.StrEnum):
    """Where a stop fills when the bar opened beyond it.

    Only stops need a policy. A limit that is gapped through fills at the open
    because the open is *better* than the limit, and a limit order is a promise
    about the worst price - that is arithmetic rather than a choice, and it is
    not configurable here or in Module 013.

    A stop is the opposite case. The market opened past the level, the stop
    became a market order there, and the fill is worse than the level - often
    much worse. This is where a large part of real trading loss lives, and an
    engine that filled every triggered stop exactly at its price would have
    removed gap risk without saying so.
    """

    OPEN = "open"
    """Fill at the bar's open. The default, and Module 013's behaviour.

    The honest reading: the level was unreachable, the order executed where the
    market actually was.
    """

    LEVEL = "level"
    """Fill at the stop price, as though the gap had not happened.

    Offered for the same reason
    :attr:`~aqrp.engine.enums.IntrabarPolicy.BEST_CASE` is: a study can *measure*
    the cost of gap risk by running both and differencing. A result produced
    under this policy is an upper bound on what the rule could have achieved,
    the model's fingerprint records it, and nothing else in this package
    defaults to it.
    """

    @property
    def is_conservative(self) -> bool:
        """Return whether the policy prices a gap against the position."""
        return self is GapPolicy.OPEN


class RemainderPolicy(enum.StrEnum):
    """What happens to the part of an order a bar could not fill.

    The decision Module 013 left open. A partial fill splits an order in two:
    the quantity that traded, and a remainder that has to go somewhere. Three
    destinations exist and each corresponds to a real venue behaviour; which one
    applies is a property of the order's time in force, resolved by
    :class:`~aqrp.execution.timeinforce.TimeInForceRules`. Recorded in
    ``docs/adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md``.
    """

    REST = "rest"
    """The remainder keeps working, on its original terms.

    It is **not** re-priced: a limit at 100 that filled half stays a limit at
    100. Re-pricing a resting order is a decision the strategy did not make, and
    an execution layer that made it would be trading a different rule from the
    one under test.
    """

    CANCEL = "cancel"
    """The remainder is cancelled at the bar it failed to fill on.

    Immediate-or-cancel. The cancellation is recorded in the order ledger with
    :attr:`~aqrp.engine.enums.RejectionReason.EXPIRED`, and the order can never
    trade again - which the execution model enforces itself rather than relying
    on the engine's next-bar expiry sweep, because under same-bar fill timing
    there is a second matching pass at the same index.
    """

    REJECT_PARTIAL = "reject_partial"
    """No partial fill is permitted at all: fill in full or cancel.

    Fill-or-kill. The order is refused with
    :attr:`~aqrp.engine.enums.RejectionReason.INSUFFICIENT_LIQUIDITY` the moment
    a bar cannot absorb the whole of it, so no quantity ever trades.
    """


class LiquidityFallback(enum.StrEnum):
    """What a liquidity model does when the bar reports no usable volume.

    Many venues publish no volume at all - most retail FX feeds among them - so
    "volume is zero" and "volume is unknown" look identical in an OHLCV bar.
    A liquidity model cannot tell them apart and must not guess, so the choice
    is the caller's and is recorded.
    """

    IGNORE = "ignore"
    """Apply no constraint. The default, and the only safe default.

    A volume-driven cap that silently binds on a feed reporting no volume would
    disable every FX backtest, and the failure would look like a strategy that
    stopped trading rather than like a configuration mistake.
    """

    NO_FILL = "no_fill"
    """Fill nothing on this bar; the order stays working.

    The conservative reading for a study on a feed that genuinely reports
    volume, where a zero means the instrument did not trade.
    """

    REFUSE = "refuse"
    """Refuse the order outright, with
    :attr:`~aqrp.engine.enums.RejectionReason.INSUFFICIENT_LIQUIDITY`.

    For a study where a bar without volume invalidates the fill rather than
    postponing it.
    """


class FeeKind(enum.StrEnum):
    """What a charge is, so a cost breakdown can say who took the money.

    A single "fees" number cannot be checked against a venue's published
    schedule, and a researcher who cannot check it will not question it.
    """

    EXCHANGE = "exchange"
    """Levied by the venue on the execution."""

    REGULATORY = "regulatory"
    """Levied by a regulator, often on one side only."""

    CLEARING = "clearing"
    """Levied by the clearing house."""

    BROKER = "broker"
    """Levied by the intermediary, over and above its commission."""

    FUNDING = "funding"
    """Financing charged on the trade itself.

    **Not** a per-bar carry accrual on an open position: the engine has no hook
    that fires while a position is merely held, so overnight financing cannot be
    modelled here and belongs to Module 015. A one-off financing charge levied
    at execution is expressible; a nightly swap is not, and this package says so
    rather than approximating it.
    """

    OTHER = "other"
    """Anything the four named categories do not cover, named by the schedule."""


class ExecutionReason(enum.StrEnum):
    """Why a fill happened at the price it did.

    Recorded on the fill so that a reader of the ledger can tell a stop that
    triggered at its level from one that gapped through it, without re-deriving
    the answer from the bar. The distinction is diagnostic: a rule whose stops
    mostly gap is a rule whose backtested risk is understated by the level it
    set.
    """

    MARKET_OPEN = "market_open"
    """A market order at the open of the first bar it could trade on."""

    SAME_BAR_CLOSE = "same_bar_close"
    """A market order at the close of the bar that produced it.

    Look-ahead unless the order was genuinely routed before the auction. The
    engine warns when the timing is enabled.
    """

    LIMIT_LEVEL = "limit_level"
    """A limit order at exactly its limit price."""

    LIMIT_GAP = "limit_gap"
    """A limit order filled *better* than its price, because the bar opened
    through it."""

    STOP_LEVEL = "stop_level"
    """A stop order at exactly its stop price."""

    STOP_GAP = "stop_gap"
    """A stop order filled *worse* than its price, because the bar opened
    through it. Where gap risk shows up."""

    STOP_LIMIT = "stop_limit"
    """A stop-limit order whose stop triggered and whose limit was reached."""

    UNKNOWN = "unknown"
    """Recorded by a model that did not state one, or read back from a note that
    carries none. Never inferred: guessing the reason from the price would be
    the same guess this enumeration exists to avoid."""

    @classmethod
    def from_note(cls, note: str) -> ExecutionReason:
        """Return the reason a ledger note leads with.

        Args:
            note: The note an execution model wrote onto the fill.

        Returns:
            The reason, or :attr:`UNKNOWN` when the note does not begin with
            one. Notes written by other execution models - Module 013's included
            - carry no reason and read back as ``UNKNOWN`` rather than as a
            plausible guess.

        Example:
            >>> ExecutionReason.from_note("stop_gap: filled at 90, level was 96")
            <ExecutionReason.STOP_GAP: 'stop_gap'>
            >>> ExecutionReason.from_note("gapped through the level")
            <ExecutionReason.UNKNOWN: 'unknown'>
        """
        token = note.split(":", 1)[0].strip()
        members = {member.value for member in cls}
        return cls(token) if token in members else cls.UNKNOWN
