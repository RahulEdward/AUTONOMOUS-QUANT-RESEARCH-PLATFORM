"""Typed failures the engine raises.

Three kinds of thing can go wrong in a backtest and they must not be confused,
because the correct response to each is different:

**The request is wrong.** Missing data, a strategy that does not satisfy the
protocol, a negative starting balance. Raised before the loop starts, from
:class:`EngineConfigurationError` and its siblings. Nothing has been simulated,
so nothing is lost.

**The simulation cannot proceed honestly.** A bar in which both the stop and the
target were reachable and the configured policy refuses to guess; an accounting
identity that no longer holds; a component that tried to read past the cursor.
These are :class:`LookaheadError`, :class:`IntrabarAmbiguityError` and
:class:`AccountingError`, and they abort the run. A backtest that continues past
one of these produces a number, and the number is fiction.

**The order cannot be executed.** Insufficient margin, a reduce-only order that
would increase exposure, a size below the instrument's minimum. These are *not*
exceptions: they are :class:`~aqrp.domain.orders.OrderResult` values with a
terminal ``REJECTED`` status and a reason, recorded in the order ledger.
Refusing an order is normal market behaviour and a strategy that generates
impossible orders is a finding, not a crash.

Every class here derives from :class:`~aqrp.core.errors.PlatformError`, so each
carries a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "AccountingError",
    "BacktestError",
    "EngineConfigurationError",
    "IntrabarAmbiguityError",
    "LookaheadError",
    "MarketDataError",
    "StrategyContractError",
    "StrategyExecutionError",
]


class BacktestError(PlatformError):
    """Base class for every failure originating in the backtest engine."""


class EngineConfigurationError(BacktestError):
    """The request cannot be run as specified.

    Raised before any bar is processed - an unrunnable request must fail
    immediately rather than after ten minutes of replay.
    """


class MarketDataError(BacktestError):
    """The supplied series cannot be replayed.

    Unsorted timestamps, duplicate instants, a symbol with no bars. Distinct
    from :class:`~aqrp.core.errors.DataIntegrityError` - which describes data
    that is wrong - because this describes data that may be perfectly correct
    and is still not something an event loop can advance through.
    """


class LookaheadError(BacktestError):
    """A component tried to read market data the loop has not reached.

    This is the error that must never be seen in a passing run, and the whole
    reason :class:`~aqrp.engine.view.MarketView` exists. It is raised rather
    than clamped: silently returning the last available bar would turn a
    look-ahead bug into a plausible result.
    """


class IntrabarAmbiguityError(BacktestError):
    """A bar could have hit both the stop and the target, and guessing is barred.

    Raised only under :attr:`~aqrp.engine.enums.IntrabarPolicy.REJECT`. The
    other policies resolve the ambiguity by a stated rule; this one exists for
    studies where an ambiguous bar must be surfaced rather than assumed away.
    """


class AccountingError(BacktestError):
    """An accounting identity no longer holds.

    Equity that is not balance plus unrealised profit, a position whose realised
    profit does not reconcile with its trades, cash that changed without a
    corresponding entry. Aborts the run at the event that first exhibits the
    drift, where the cause is still identifiable.
    """


class StrategyContractError(BacktestError):
    """The submitted object does not satisfy the strategy protocol.

    Checked once, before the run, naming every missing member - rather than
    failing on the first bar with an ``AttributeError`` that names one.
    """


class StrategyExecutionError(BacktestError):
    """The strategy raised while the engine was calling it.

    Wrapped rather than propagated bare so the failure carries the bar index,
    the timestamp and the strategy identity: "which bar" is the first question
    anyone asks, and a raw traceback from inside a user rule does not answer it.
    """
