"""Typed failures the execution layer raises.

Two kinds, and the distinction is the same one Module 013 draws: a *refused
order* is data and is recorded in the ledger, while a *broken configuration* is
an exception raised before anything is simulated.

Nothing here is raised for an order that cannot trade. An order too large for
the bar, a fill-or-kill that no bar can absorb, an immediate-or-cancel whose
remainder expires - those are :class:`~aqrp.engine.specs.MatchResult` refusals
carrying a :class:`~aqrp.engine.enums.RejectionReason`, which end up in the
order ledger where a researcher can count them. Raising on them would abort a
run over one order a venue would simply have declined.

What is raised is a cost or execution model that cannot produce a defensible
number: a negative commission, a spread that pushed a fill price below zero, a
stochastic model with no seed, a re-costing asked to price a fill against a bar
it was not given. Every one of those is a mistake in the *specification* of a
study rather than an event inside it, and repairing one silently is how a
backtest ends up describing a market that does not exist.
"""

from __future__ import annotations

from aqrp.engine.errors import BacktestError

__all__ = ["ExecutionConfigurationError", "RecostingError"]


class ExecutionConfigurationError(BacktestError):
    """An execution or cost model cannot be used as specified.

    A negative charge, a participation rate outside ``(0, 1]``, a latency in
    fractional bars, a fill price driven to zero or below by the costs applied
    to it. Raised at construction wherever the mistake is visible there, and at
    the offending fill otherwise - never repaired, because a cost model quietly
    clamped to something usable produces a result that looks fine and describes
    nothing.
    """


class RecostingError(BacktestError):
    """A recorded order stream cannot be re-priced as asked.

    The stream is missing the bars a volume-aware or volatility-aware model
    needs, or names an instrument the supplied trading terms do not cover.
    Distinguished from :class:`ExecutionConfigurationError` because the fix is
    different: the cost model is fine and the *inputs* to the re-costing are
    incomplete.
    """
