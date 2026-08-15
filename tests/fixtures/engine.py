"""Shared building blocks for the backtest-engine suite.

Every fixture here is small enough that its expected outcome can be worked out
on paper. That is the point: a reference test whose expected value came out of
the engine is a test that the engine agrees with itself, and the engine is the
thing under test.

The strategies are deliberately trivial and deliberately varied - one that never
trades, one that always holds, one that reverses, one that scales out, and one
that reads the future. The last is a *control*: the leakage tests assert that it
is detected, so a passing leakage suite is known to be capable of failing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.domain.chunks import BarChunk
from aqrp.engine import TradingSpec

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.engine import StrategyContext

__all__ = [
    "AlwaysLong",
    "BuyOnceStrategy",
    "FutureReadingStrategy",
    "MeanReversionStrategy",
    "NeverTrades",
    "RecordingStrategy",
    "ReversingStrategy",
    "ScaleOutStrategy",
    "WholeSeriesNormaliser",
    "bars",
    "flat_spec",
    "ramp",
    "unit_spec",
    "wave",
]


def bars(
    opens: Sequence[float],
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    closes: Sequence[float] | None = None,
    volumes: Sequence[float] | None = None,
    *,
    start: str = "2026-01-01",
    freq: str = "D",
) -> BarChunk:
    """Build a chunk from price lists, defaulting the columns sensibly.

    Args:
        opens: Opening prices, one per bar.
        highs: High prices; the maximum of open and close when omitted.
        lows: Low prices; the minimum of open and close when omitted.
        closes: Closing prices; the opens when omitted.
        volumes: Volumes; one per bar when omitted.
        start: First timestamp.
        freq: Spacing - ``D`` for days, ``h`` for hours, ``m`` for minutes.

    Returns:
        The chunk.
    """
    count = len(opens)
    closes = list(closes) if closes is not None else list(opens)
    pairs = list(zip(opens, closes, strict=True))
    highs = list(highs) if highs is not None else [max(o, c) for o, c in pairs]
    lows = list(lows) if lows is not None else [min(o, c) for o, c in pairs]
    volumes = list(volumes) if volumes is not None else [1.0] * count
    step = {"D": np.timedelta64(1, "D"), "h": np.timedelta64(1, "h"), "m": np.timedelta64(1, "m")}[
        freq
    ]
    stamps = np.datetime64(start, "ns") + np.arange(count) * step.astype("timedelta64[ns]")
    return BarChunk.from_arrays(stamps, list(opens), highs, lows, closes, volumes)


def ramp(count: int, *, start: float = 100.0, step: float = 1.0, freq: str = "D") -> BarChunk:
    """Build a series that rises by a fixed amount each bar.

    Args:
        count: How many bars.
        start: The first bar's price.
        step: How much each bar rises.
        freq: Bar spacing.

    Returns:
        A chunk whose open, high, low and close are all the same price - so
        every fill price in a test is unambiguous and any difference in the
        result comes from the engine rather than from the bar's shape.
    """
    prices = [start + step * index for index in range(count)]
    return bars(prices, prices, prices, prices, freq=freq)


def wave(
    count: int,
    *,
    amplitude: float = 5.0,
    period: float = 17.0,
    base: float = 100.0,
    freq: str = "D",
) -> BarChunk:
    """Build an oscillating series with a mild upward drift.

    Args:
        count: How many bars.
        amplitude: Height of the oscillation.
        period: Bars per cycle.
        base: The starting level.
        freq: Bar spacing.

    Returns:
        A chunk that both rises and falls, so a rule has something to be right
        and wrong about - and so a truncated prefix has a genuinely different
        mean from the whole series.
    """
    index = np.arange(count, dtype=float)
    closes = base + amplitude * np.sin(index / period * 2 * np.pi) + index * 0.05
    opens = np.concatenate(([base], closes[:-1]))
    highs = np.maximum(opens, closes) + 0.2
    lows = np.minimum(opens, closes) - 0.2
    return bars(
        opens.tolist(),
        highs.tolist(),
        lows.tolist(),
        closes.tolist(),
        [10.0] * count,
        freq=freq,
    )


def unit_spec(symbol: str = "X", **overrides: Any) -> TradingSpec:
    """Return trading terms where one point of price is one currency unit.

    Args:
        symbol: The instrument.
        **overrides: Fields to change.

    Returns:
        The specification. Contract size one, leverage one, no minimum size -
        so a hand calculation needs no multiplication.
    """
    spec = TradingSpec.equity(symbol, tick_size=0.0001)
    return TradingSpec(
        instrument=spec.instrument,
        minimum_size=overrides.pop("minimum_size", 0.0),
        size_step=overrides.pop("size_step", 0.0),
        leverage=overrides.pop("leverage", 1.0),
        short_selling=overrides.pop("short_selling", True),
        maximum_size=overrides.pop("maximum_size", None),
    )


def flat_spec(symbol: str = "X", *, leverage: float = 100.0) -> TradingSpec:
    """Return terms with enough leverage that margin never refuses an order.

    Args:
        symbol: The instrument.
        leverage: How much leverage.

    Returns:
        The specification. For tests about something other than margin.
    """
    return unit_spec(symbol, leverage=leverage)


class NeverTrades:
    """A strategy that does nothing at all."""

    strategy_id = "never_trades"
    version = "1.0.0"

    def on_bar(self, context: StrategyContext) -> None:
        """Do nothing."""


class BuyOnceStrategy:
    """Buys a fixed size on a named bar and never acts again."""

    strategy_id = "buy_once"
    version = "1.0.0"

    def __init__(self, *, at: int = 0, quantity: float = 1.0, **order: Any) -> None:
        """Configure the single order.

        Args:
            at: The replay index to submit on.
            quantity: The size to ask for.
            **order: Extra keyword arguments passed straight to ``buy``.
        """
        self.at = at
        self.quantity = quantity
        self.order = order

    def on_bar(self, context: StrategyContext) -> None:
        """Submit the order on the configured bar."""
        if context.index == self.at:
            context.buy(quantity=self.quantity, **self.order)


class AlwaysLong:
    """Holds one unit long from the first opportunity to the end."""

    strategy_id = "always_long"
    version = "1.0.0"

    def __init__(self, quantity: float = 1.0) -> None:
        """Configure the size.

        Args:
            quantity: How much to hold.
        """
        self.quantity = quantity

    def on_bar(self, context: StrategyContext) -> None:
        """Buy when flat."""
        if not context.has_position():
            context.buy(quantity=self.quantity)


class ReversingStrategy:
    """Flips between long and short every ``period`` bars."""

    strategy_id = "reversing"
    version = "1.0.0"

    def __init__(self, *, period: int = 3, quantity: float = 1.0) -> None:
        """Configure the cadence.

        Args:
            period: How many bars between reversals.
            quantity: The size to hold each way.
        """
        self.period = period
        self.quantity = quantity

    def on_bar(self, context: StrategyContext) -> None:
        """Reverse on every ``period``-th bar."""
        if context.index % self.period:
            return
        held = context.quantity()
        if held <= 0:
            context.buy(quantity=self.quantity + max(0.0, -held))
        else:
            context.sell(quantity=self.quantity + held)


class ScaleOutStrategy:
    """Buys once, then exits half the position on each later bar."""

    strategy_id = "scale_out"
    version = "1.0.0"

    def on_bar(self, context: StrategyContext) -> None:
        """Enter once, then halve the position each bar."""
        if context.index == 0:
            context.buy(quantity=4.0)
        elif context.has_position() and context.index >= 2:
            context.close(fraction=0.5)


class RecordingStrategy:
    """Records what it was shown, and trades nothing.

    The instrument for asserting on what a strategy can see: it keeps the close
    it was given at each bar, so a test can compare two runs' *observations*
    rather than only their results.
    """

    strategy_id = "recording"
    version = "1.0.0"

    def __init__(self) -> None:
        """Start with empty records."""
        self.closes: list[float] = []
        self.equities: list[float] = []
        self.timestamps: list[str] = []

    def on_bar(self, context: StrategyContext) -> None:
        """Record this bar's close, the account's equity and the instant."""
        self.closes.append(context.market.close.value)
        self.equities.append(context.equity)
        self.timestamps.append(context.now.isoformat())


class MeanReversionStrategy:
    """An honest rule: compares the close to a trailing mean it can see.

    The window is read through :meth:`~aqrp.engine.view.SeriesView.window`, so
    everything it uses is at or before the current bar. It exists as the
    *positive* control for the truncation invariant - a rule that must pass it.
    """

    strategy_id = "mean_reversion"
    version = "1.0.0"

    def __init__(self, *, window: int = 10, quantity: float = 1.0) -> None:
        """Configure the window.

        Args:
            window: How many bars the mean is taken over.
            quantity: The size to hold.
        """
        self.window = window
        self.quantity = quantity

    def on_bar(self, context: StrategyContext) -> None:
        """Hold when the close is below its trailing mean, otherwise be flat."""
        closes = context.market.close
        if not closes.is_ready(self.window):
            return
        mean = float(np.mean(closes.window(self.window)))
        if closes.value < mean and not context.has_position():
            context.buy(quantity=self.quantity)
        elif closes.value > mean and context.has_position():
            context.close()


class FutureReadingStrategy:
    """A control that peeks at the next bar's close.

    It cannot do this through the context - :class:`~aqrp.engine.view.SeriesView`
    refuses a positive offset - so it is handed the raw series and reads it by
    index, which is exactly what a rule reaching around the API would do.

    Used to show two things: that the engine cannot stop a strategy that goes
    outside its API, and that such a strategy produces a result no honest rule
    could.
    """

    strategy_id = "future_reading"
    version = "1.0.0"

    def __init__(self, closes: Sequence[float], *, lookahead: int = 1) -> None:
        """Capture the whole series.

        Args:
            closes: Every close in the series, including the ones after now.
            lookahead: How many bars ahead to peek.
        """
        self.closes = list(closes)
        self.lookahead = lookahead

    def on_bar(self, context: StrategyContext) -> None:
        """Buy when the future is higher than the present, sell when lower."""
        ahead = context.index + self.lookahead
        if ahead >= len(self.closes):
            return
        rises = self.closes[ahead] > self.closes[context.index]
        if rises and not context.has_position():
            context.buy(quantity=1.0)
        elif not rises and context.has_position():
            context.close()


class WholeSeriesNormaliser:
    """A control that normalises against a statistic of the *whole* series.

    The classic look-ahead, and the one a bar-by-bar API cannot prevent: nothing
    it does at bar *i* reads a bar after *i*, yet its decision at bar *i*
    depends on every bar in the file, because the mean it compares against was
    computed from all of them.

    Its purpose is to **fail** the truncation invariant. Truncating the series
    moves the mean, which changes its decisions at bars well inside the overlap
    - which is exactly what the invariant is looking for. A leakage suite in
    which this strategy passes is a leakage suite that is not testing anything.
    """

    strategy_id = "whole_series_normaliser"
    version = "1.0.0"

    def __init__(self, closes: Sequence[float], *, quantity: float = 1.0) -> None:
        """Capture the statistic before the run starts.

        Args:
            closes: Every close in the series.
            quantity: The size to hold.
        """
        self.mean = float(np.mean(np.asarray(closes, dtype=float)))
        self.quantity = quantity

    def on_bar(self, context: StrategyContext) -> None:
        """Hold when the close is below the whole series' mean."""
        close = context.market.close.value
        if close < self.mean and not context.has_position():
            context.buy(quantity=self.quantity)
        elif close > self.mean and context.has_position():
            context.close()
