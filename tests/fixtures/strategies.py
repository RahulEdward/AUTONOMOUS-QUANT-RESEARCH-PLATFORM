"""Fixtures for Module 016: a bar-at-a-time harness, and rules that misbehave.

The harness drives a strategy over a series **without a backtest engine**. It
builds the same objects Module 013 would - one `ReplayCursor`, one `MarketView`
per instrument, one `ColumnEngine` for the declared dependencies, one
`StrategyContext` - and steps the cursor itself. That is what makes the
determinism, snapshot and look-ahead tests possible at the level they need to be
asserted at: they are claims about the *rule's decisions*, and running them
through the engine would mix in the engine's fills, costs and accounting.

Positions are kept by a toy book that assumes every intent fills at the next
bar's open for exactly the size it asked for. It is deliberately crude and
deliberately visible: it exists so that a rule which branches on its own exposure
has an exposure to branch on. Anything that depends on a *real* fill is asserted
through `run_strategy` in the integration suite instead.

The misbehaving rules at the bottom are the controls. A look-ahead suite whose
detector has never been observed failing proves nothing, so
:class:`FutureReadingRule` and :class:`WholeSeriesRule` are asserted to be caught.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from aqrp.domain.enums import Side
from aqrp.domain.positions import Position
from aqrp.engine.accounting import AccountState
from aqrp.engine.columns import ColumnEngine
from aqrp.engine.context import StrategyContext
from aqrp.engine.request import align_dataset
from aqrp.engine.view import MarketView, ReplayCursor
from aqrp.strategies.base import SignalStrategy
from aqrp.strategies.context import DecisionContext
from aqrp.strategies.enums import Signal, SizingMethod
from aqrp.strategies.parameters import Parameter, ParameterSchema
from aqrp.strategies.spec import Dependencies

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.domain.chunks import BarChunk
    from aqrp.strategies.intents import OrderIntent
    from aqrp.strategies.protocol import Strategy

__all__ = [
    "CountingRule",
    "FutureReadingRule",
    "HarnessStep",
    "PriceCrossRule",
    "StrategyHarness",
    "UndeclaredColumnRule",
    "WholeSeriesRule",
    "flat_account",
    "steps_through",
]

#: Starting equity for the harness's synthetic account. Large enough that a
#: percent-of-equity instruction produces a size a venue would accept.
HARNESS_EQUITY = 100_000.0


def flat_account(index: int, moment: datetime) -> AccountState:
    """Return an unchanging account snapshot for the harness.

    Args:
        index: The replay index.
        moment: The instant.

    Returns:
        A frozen snapshot with constant equity. Constant on purpose: a harness
        that moved equity would make a percent-of-equity rule's decisions depend
        on the harness's own arithmetic rather than on the rule.
    """
    return AccountState(
        timestamp=moment,
        index=index,
        balance=HARNESS_EQUITY,
        equity=HARNESS_EQUITY,
        unrealised_pnl=0.0,
        realised_pnl=0.0,
        used_margin=0.0,
        free_margin=HARNESS_EQUITY,
        peak_equity=HARNESS_EQUITY,
    )


class HarnessStep:
    """What one bar of a harness run produced.

    Attributes:
        index: The replay index.
        timestamp: The instant, UTC.
        intents: The requests the rule emitted on this bar.
        signals: The conclusions it drew.
        warm: Whether the rule was called at all.
    """

    __slots__ = ("index", "intents", "signals", "timestamp", "warm")

    def __init__(
        self,
        *,
        index: int,
        timestamp: datetime,
        intents: tuple[OrderIntent, ...],
        signals: tuple[Any, ...],
        warm: bool,
    ) -> None:
        self.index = index
        self.timestamp = timestamp
        self.intents = intents
        self.signals = signals
        self.warm = warm

    def keys(self) -> tuple[tuple[str, str, str, str], ...]:
        """Return a comparable summary of the requests, without identifiers."""
        return tuple(
            (intent.instrument, str(intent.side), intent.purpose, str(intent.sizing))
            for intent in self.intents
        )

    def __repr__(self) -> str:
        return f"HarnessStep(index={self.index}, intents={len(self.intents)}, warm={self.warm})"


class StrategyHarness:
    """Steps a strategy through a series one bar at a time, without an engine."""

    def __init__(
        self,
        strategy: Strategy,
        data: Mapping[str, BarChunk],
        *,
        track_positions: bool = True,
    ) -> None:
        """Build the same bounded context Module 013 would, and hold the cursor.

        Args:
            strategy: The rule to drive.
            data: Bars keyed by symbol.
            track_positions: Whether the toy book applies emitted intents. When
                false the rule always sees itself flat, which is what a pure
                signal comparison wants.
        """
        self.strategy = strategy
        self.spec = strategy.spec
        self.aligned = align_dataset(dict(data))
        self.cursor = ReplayCursor(length=len(self.aligned))
        self.columns = ColumnEngine(
            aligned=self.aligned,
            cursor=self.cursor,
            indicators=self.spec.indicator_entries(),
            features=self.spec.feature_entries(),
        )
        self.engine_context = StrategyContext(
            cursor=self.cursor,
            markets={
                symbol: MarketView(
                    symbol,
                    self.aligned.chunks[symbol],
                    self.cursor,
                    alive=self.aligned.alive[symbol],
                )
                for symbol in self.aligned.symbols
            },
            indicators=self.columns.indicator_views(),
            features=self.columns.feature_views(),
        )
        self.state = getattr(strategy, "state", None)
        self.context = DecisionContext(spec=self.spec, state=self.state, engine=self.engine_context)
        self.track_positions = track_positions
        self._book: dict[str, float] = {}
        self._pending: list[OrderIntent] = []
        self.steps: list[HarnessStep] = []

    def step(self) -> HarnessStep:
        """Advance one bar, apply anything pending, and call the rule.

        Returns:
            What the bar produced.
        """
        index = self.cursor.advance()
        moment = _moment(self.aligned.timeline[index])
        if self.track_positions:
            self._apply_pending()
        self.engine_context.refresh(
            state=flat_account(index, moment), positions=self._positions(moment)
        )
        if self.state is not None:
            self.state.observe()
            self.state.tick()
        warm = self.context.is_warm
        if warm:
            self.strategy.on_bar(self.context)
        signals = self.context.drain_signals()
        intents = self.context.drain_intents()
        self._pending.extend(intents)
        step = HarnessStep(
            index=index, timestamp=moment, intents=intents, signals=signals, warm=warm
        )
        self.steps.append(step)
        return step

    def run(self, *, until: int | None = None) -> list[HarnessStep]:
        """Step to the end of the series, or to a given index.

        Args:
            until: The last index to visit, inclusive. The whole series when
                omitted.

        Returns:
            Every step taken by this call.
        """
        stop = len(self.aligned) - 1 if until is None else until
        produced: list[HarnessStep] = []
        while self.cursor.index < stop:
            produced.append(self.step())
        return produced

    def fast_forward(self, index: int) -> None:
        """Move the cursor to an index without calling the rule or its state.

        Args:
            index: The index to stop at, inclusive.

        This is what a *resume* looks like: the replay is somewhere in the
        middle, the rule's state came from a snapshot rather than from having
        been stepped, and nothing about the skipped bars touched it.
        """
        while self.cursor.index < index:
            self.cursor.advance()

    def emitted(self) -> list[tuple[int, tuple[tuple[str, str, str, str], ...]]]:
        """Return every bar that produced a request, as comparable summaries."""
        return [(step.index, step.keys()) for step in self.steps if step.intents]

    # -- the toy book ----------------------------------------------------------

    def _apply_pending(self) -> None:
        """Fill everything emitted on the previous bar, at the size it asked for."""
        for intent in self._pending:
            signed = intent.side.sign * _requested_size(intent)
            held = self._book.get(intent.instrument, 0.0)
            self._book[intent.instrument] = 0.0 if intent.reduce_only else held + signed
        self._pending.clear()

    def _positions(self, moment: datetime) -> dict[str, Position]:
        """Return the toy book as frozen domain records."""
        return {
            symbol: Position(
                symbol=symbol,
                side=Side.BUY if quantity > 0 else Side.SELL,
                quantity=abs(quantity),
                average_entry_price=float(self.aligned.chunks[symbol].close[self.cursor.index]),
                opened_at=moment,
            )
            for symbol, quantity in self._book.items()
            if quantity != 0.0
        }


def steps_through(
    strategy: Strategy, data: Mapping[str, BarChunk], *, until: int | None = None
) -> list[HarnessStep]:
    """Run a rule through a harness and return every step.

    Args:
        strategy: The rule.
        data: Bars keyed by symbol.
        until: The last index to visit, inclusive.

    Returns:
        The steps.
    """
    harness = StrategyHarness(strategy, data)
    harness.run(until=until)
    return harness.steps


def _requested_size(intent: OrderIntent) -> float:
    """Return one unit of exposure for the toy book.

    Args:
        intent: The request.

    Returns:
        The stated quantity for a fixed-quantity instruction, and one otherwise.
        The book is a test double; what matters to a rule branching on its own
        exposure is the sign, not the size.
    """
    return intent.sizing.value if intent.sizing.method is SizingMethod.FIXED_QUANTITY else 1.0


def _moment(stamp: np.datetime64) -> datetime:
    """Convert a NumPy timestamp to an aware UTC datetime."""
    nanoseconds = int(stamp.astype("datetime64[ns]").astype("int64"))
    return datetime.fromtimestamp(nanoseconds / 1e9, tz=UTC)


# ==============================================================================
# Rules, well-behaved and otherwise
# ==============================================================================


class PriceCrossRule(SignalStrategy):
    """Long while the close is above a level, flat below it. No dependencies."""

    STRATEGY_ID: ClassVar[str] = "price_cross"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Long above a fixed level."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema(
        parameters=(Parameter.real("level", 100.0, "The level to compare against.", minimum=0.0),)
    )

    __slots__ = ()

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        return Signal.LONG if context.price(symbol) > self.parameters.real("level") else Signal.FLAT


class CountingRule(SignalStrategy):
    """Counts its calls in state and holds. Exercises the state round trip."""

    STRATEGY_ID: ClassVar[str] = "counting_rule"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Counts decisions in state."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema(
        parameters=(Parameter.integer("history", 3, "Bars of history required.", minimum=0),)
    )

    __slots__ = ()

    def declare(self, parameters: Any) -> Dependencies:
        return Dependencies(history=parameters.integer("history"))

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        seen = context.state.increment(f"decisions_{symbol}")
        context.state.set_value(f"last_{symbol}", context.price(symbol))
        context.state.set_regime("counting")
        return Signal.LONG if seen % 2 == 1 else Signal.FLAT


class UndeclaredColumnRule(SignalStrategy):
    """Reads an indicator column it never declared. Must be refused."""

    STRATEGY_ID: ClassVar[str] = "undeclared_column"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Reaches for a column outside its declaration."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema()

    __slots__ = ()

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        context.indicator_value("indicator_sma_5", symbol)
        return Signal.LONG


class FutureReadingRule(SignalStrategy):
    """Asks a bounded view for the next bar. Must raise rather than answer."""

    STRATEGY_ID: ClassVar[str] = "future_reading"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Reaches one bar forward through the price view."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema()

    __slots__ = ()

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        return Signal.LONG if context.closes(symbol)[1] > context.price(symbol) else Signal.FLAT


class WholeSeriesRule(SignalStrategy):
    """Normalises against a statistic of the whole file, taken at construction.

    The leak the API cannot prevent: it reads nothing beyond the cursor at
    decision time, and every decision still depends on bars that had not
    happened. It exists to be caught by the truncation invariant, and a suite in
    which it passes is a suite whose detector is broken.
    """

    STRATEGY_ID: ClassVar[str] = "whole_series"
    VERSION: ClassVar[str] = "1.0.0"
    SUMMARY: ClassVar[str] = "Compares the close with the whole series' mean."
    PARAMETERS: ClassVar[ParameterSchema] = ParameterSchema()

    __slots__ = ("_mean",)

    def __init__(self, *, universe: Sequence[str], closes: Sequence[float], **parameters: Any):
        super().__init__(universe=universe, **parameters)
        self._mean = float(np.mean(closes))

    def decide(self, context: DecisionContext, symbol: str) -> Signal:
        return Signal.LONG if context.price(symbol) > self._mean else Signal.FLAT
