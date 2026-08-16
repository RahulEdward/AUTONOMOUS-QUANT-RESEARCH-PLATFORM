"""What the rule concluded and what it asked for, kept so it can be checked.

A backtest result says what happened to the orders that reached the book. It
cannot say what the rule *wanted*, and the difference is where most of the
interesting failures live: a rule whose every intent is refused for size, a rule
that signals five hundred times and emits four intents, a rule that asks for
risk-per-trade sizing on an instrument with no stop. All three produce a result
that looks like a rule which simply did not trade much.

The journal is the record of the strategy's own side of that boundary. It holds
signals, the intents they produced, and the intents that were **declined before
submission** with the reason - which is the one class of refusal Module 013 never
sees, because a declined intent is one the runner never handed it.

**It is bounded.** A five-million-bar run over a rule that concludes something
every bar would accumulate five million frozen records, and the memory would
arrive as a mysterious plateau rather than as a stated cost. The journal counts
everything and *stores* up to :attr:`StrategyJournal.capacity` of each kind,
recording once that it stopped. A capacity of zero counts without storing, which
is the setting a long production sweep wants.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aqrp.strategies.intents import OrderIntent
    from aqrp.strategies.signals import StrategySignal

__all__ = ["DEFAULT_JOURNAL_CAPACITY", "DeclinedIntent", "StrategyJournal"]

#: How many records of each kind a journal stores by default. Large enough that
#: a normal study keeps everything, small enough that a five-million-bar sweep
#: cannot be surprised by the memory.
DEFAULT_JOURNAL_CAPACITY = 100_000


@dataclass(frozen=True, slots=True, kw_only=True)
class DeclinedIntent:
    """An intent the runner refused to submit, and why.

    Attributes:
        intent: What the rule asked for.
        reason: Why it was not submitted, in the words of whatever declined it.

    Declining is not rejecting. A *rejection* is Module 013's or Module 015's
    answer to an order it was given; a decline happens earlier, when the intent
    could not be turned into an order at all - most often because the requested
    sizing basis had nothing to work with. Both are recorded, in the place that
    knows about them.
    """

    intent: OrderIntent
    reason: str

    def describe(self) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping."""
        return {"intent": self.intent.describe(), "reason": self.reason}


class StrategyJournal:
    """The strategy's own audit trail for one run.

    Attributes:
        capacity: How many records of each kind are stored. Zero counts without
            storing.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.strategies.enums import Signal
        >>> from aqrp.strategies.intents import OrderIntent, SizingInstruction
        >>> from aqrp.strategies.signals import StrategySignal
        >>> journal = StrategyJournal()
        >>> journal.record_signal(
        ...     StrategySignal.create(
        ...         strategy_id="demo",
        ...         strategy_version="1.0.0",
        ...         timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...         instrument="X",
        ...         signal=Signal.LONG,
        ...     )
        ... )
        >>> journal.record_intent(
        ...     OrderIntent.create(
        ...         strategy_id="demo",
        ...         strategy_version="1.0.0",
        ...         timestamp=datetime(2026, 1, 5, tzinfo=UTC),
        ...         instrument="X",
        ...         side=Side.BUY,
        ...         sizing=SizingInstruction.fixed_quantity(1.0),
        ...     )
        ... )
        >>> journal.counts()["intents"]
        1
        >>> len(journal.intents)
        1
    """

    __slots__ = (
        "_declined",
        "_declined_count",
        "_intent_count",
        "_intents",
        "_signal_count",
        "_signals",
        "_truncated",
        "capacity",
    )

    def __init__(self, capacity: int = DEFAULT_JOURNAL_CAPACITY) -> None:
        """Create an empty journal.

        Args:
            capacity: How many records of each kind to store. Zero counts
                without storing.

        Raises:
            ValueError: If the capacity is negative.
        """
        if capacity < 0:
            message = f"journal capacity cannot be negative, got {capacity}"
            raise ValueError(message)
        self.capacity = capacity
        self._signals: list[StrategySignal] = []
        self._intents: list[OrderIntent] = []
        self._declined: list[DeclinedIntent] = []
        self._signal_count = 0
        self._intent_count = 0
        self._declined_count = 0
        self._truncated = False

    # -- recording -------------------------------------------------------------

    def record_signal(self, signal: StrategySignal) -> None:
        """Record one conclusion.

        Args:
            signal: The conclusion. Counted always; stored while there is room.
        """
        self._signal_count += 1
        if len(self._signals) < self.capacity:
            self._signals.append(signal)
        else:
            self._truncated = self._truncated or self.capacity > 0

    def record_intent(self, intent: OrderIntent) -> None:
        """Record one request that was submitted.

        Args:
            intent: The request. Counted always; stored while there is room.
        """
        self._intent_count += 1
        if len(self._intents) < self.capacity:
            self._intents.append(intent)
        else:
            self._truncated = self._truncated or self.capacity > 0

    def record_declined(self, intent: OrderIntent, reason: str) -> None:
        """Record one request that was not submitted, and why.

        Args:
            intent: The request.
            reason: Why it was declined.

        Declines are stored to the same capacity as everything else, and they
        are the records most worth keeping: a run whose intents are all declined
        looks, in the backtest result alone, exactly like a rule that never
        signalled.
        """
        self._declined_count += 1
        if len(self._declined) < self.capacity:
            self._declined.append(DeclinedIntent(intent=intent, reason=reason))
        else:
            self._truncated = self._truncated or self.capacity > 0

    # -- reading ---------------------------------------------------------------

    @property
    def signals(self) -> tuple[StrategySignal, ...]:
        """Return the stored conclusions, in the order they were drawn."""
        return tuple(self._signals)

    @property
    def intents(self) -> tuple[OrderIntent, ...]:
        """Return the stored submitted requests, in emission order."""
        return tuple(self._intents)

    @property
    def declined(self) -> tuple[DeclinedIntent, ...]:
        """Return the stored declined requests, in emission order."""
        return tuple(self._declined)

    @property
    def is_truncated(self) -> bool:
        """Return whether the journal stopped storing before the run ended."""
        return self._truncated

    def __len__(self) -> int:
        """Return how many records of every kind were counted."""
        return self._signal_count + self._intent_count + self._declined_count

    def __iter__(self) -> Iterator[OrderIntent]:
        """Iterate the stored submitted requests."""
        return iter(self._intents)

    def counts(self) -> dict[str, int]:
        """Return how many records of each kind were counted.

        Returns:
            Totals, which are exact even when storage was truncated - a bounded
            journal must never make a run look quieter than it was.
        """
        return {
            "signals": self._signal_count,
            "intents": self._intent_count,
            "declined": self._declined_count,
        }

    def reasons(self) -> dict[str, int]:
        """Return how many stored declines carried each reason.

        Returns:
            A mapping from reason to count, sorted by reason. Computed from the
            stored records only, so a truncated journal reports the shape of the
            first :attr:`capacity` declines rather than of all of them.
        """
        tally: dict[str, int] = {}
        for record in self._declined:
            tally[record.reason] = tally.get(record.reason, 0) + 1
        return dict(sorted(tally.items()))

    def for_symbol(self, symbol: str) -> tuple[OrderIntent, ...]:
        """Return the stored requests for one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The requests, in emission order.
        """
        canonical = symbol.strip().upper()
        return tuple(intent for intent in self._intents if intent.instrument == canonical)

    def describe(self) -> dict[str, Any]:
        """Return the journal's summary as a JSON-ready mapping.

        Returns:
            The counts, the decline reasons and whether storage was truncated.
            Deliberately not the records themselves: a manifest holding a
            million intents is not a manifest.
        """
        return {
            "counts": self.counts(),
            "declined_reasons": self.reasons(),
            "capacity": self.capacity,
            "truncated": self._truncated,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        counts = self.counts()
        return (
            f"StrategyJournal(signals={counts['signals']}, intents={counts['intents']}, "
            f"declined={counts['declined']}, truncated={self._truncated})"
        )
