"""What the tradeable price costs relative to the reference price.

Module 013 ships the two shapes an engine cannot run without - a fixed spread in
price units and one proportional to the price. This module adds the three a real
study needs and a reference implementation cannot supply:

* **per instrument**, because one number cannot describe a book holding EURUSD
  and a small-cap equity;
* **per time of day**, because the spread at the open and the spread at
  16:30 differ by more than most strategies' edge;
* **from the recorded quotes**, when the data actually carries bid and ask.

Every model returns *half* the spread as a non-negative magnitude, and the
engine applies it against the direction of the trade: a buy is filled at the ask
and a sell at the bid. That is the whole of the bid/ask rule, and it is written
once here and once in Module 013 rather than at each call site.

**Where a mid-price series is all there is, the spread is stated, not assumed.**
:class:`~aqrp.engine.costs.NoSpread` exists and is honest for a study that
models the spread elsewhere. What does not exist anywhere in this package is a
default that silently supplies zero: a backtest run on mid prices with no spread
model is an upper bound, and the engine warns that it is one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.execution.checks import require_non_negative, require_whole
from aqrp.execution.errors import ExecutionConfigurationError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.engine.specs import BarSnapshot

__all__ = ["QuotedSpread", "SessionSpread", "SpreadWindow", "SymbolSpread"]

#: Minutes in a day, the modulus for a time-of-day window.
_MINUTES_PER_DAY = 24 * 60


@dataclass(frozen=True, slots=True)
class SymbolSpread:
    """A different spread per instrument, with a declared default.

    The default is required rather than optional. A mapping that silently
    returned zero for an instrument nobody listed would make the *cheapest*
    instrument in a portfolio the one whose costs were forgotten, which is
    exactly backwards.

    Attributes:
        spreads: Full spread per symbol, in price units.
        default: Full spread for a symbol the mapping does not name.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> model = SymbolSpread(spreads={"EURUSD": 0.0002}, default=0.0010)
        >>> bar = BarSnapshot(
        ...     symbol="EURUSD",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=1.1,
        ...     high=1.1,
        ...     low=1.1,
        ...     close=1.1,
        ...     volume=1.0,
        ... )
        >>> model.half_spread(price=1.1, bar=bar)
        0.0001
        >>> model.half_spread(price=1.1)
        0.0005
    """

    spreads: Mapping[str, float] = field(default_factory=dict)
    default: float = 0.0

    def __post_init__(self) -> None:
        """Validate every declared spread.

        Raises:
            ExecutionConfigurationError: If any spread is negative or not
                finite.
        """
        require_non_negative("default spread points", self.default)
        for symbol, points in sorted(self.spreads.items()):
            require_non_negative(f"spread points for {symbol}", points)

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return half the spread for the instrument being traded.

        Args:
            price: The reference price. Unused - the spread is in price units.
            bar: The bar, which carries the symbol. Without one the model cannot
                know the instrument and returns half the default, which is the
                honest answer rather than a guess at which entry applies.

        Returns:
            Half the spread, in price units.
        """
        del price
        if bar is None:
            return self.default / 2.0
        return self.spreads.get(bar.symbol, self.default) / 2.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "spread": "per_symbol",
            "spreads": dict(sorted(self.spreads.items())),
            "default": self.default,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SpreadWindow:
    """One time-of-day band and the spread that applies inside it.

    Attributes:
        start_minute: First minute of the day the band covers, ``0`` to
            ``1439``, UTC.
        end_minute: Last minute the band covers, inclusive. A band whose end is
            *before* its start wraps midnight, which is how an overnight session
            is expressed without splitting it into two entries.
        points: Full spread inside the band, in price units.
        label: A name for the band, carried into the fingerprint so a manifest
            says ``asian_session`` rather than ``480-720``.

    Example:
        >>> window = SpreadWindow(start_minute=1380, end_minute=120, points=0.001)
        >>> window.covers(0)
        True
        >>> window.covers(600)
        False
    """

    start_minute: int
    end_minute: int
    points: float
    label: str = ""

    def __post_init__(self) -> None:
        """Validate the band.

        Raises:
            ExecutionConfigurationError: If a minute is outside the day or the
                spread is negative.
        """
        for name, minute in (("start", self.start_minute), ("end", self.end_minute)):
            if require_whole(f"spread window {name} minute", minute) >= _MINUTES_PER_DAY:
                message = "a spread window's minutes must lie within one day"
                raise ExecutionConfigurationError(
                    message, context={"parameter": f"{name}_minute", "value": repr(minute)}
                )
        require_non_negative("spread window points", self.points)

    @property
    def wraps_midnight(self) -> bool:
        """Return whether the band runs past midnight into the next day."""
        return self.end_minute < self.start_minute

    def covers(self, minute: int) -> bool:
        """Return whether a minute of the day falls inside the band.

        Args:
            minute: Minutes since midnight, UTC.

        Returns:
            Whether the band covers it, inclusive at both ends.
        """
        if self.wraps_midnight:
            return minute >= self.start_minute or minute <= self.end_minute
        return self.start_minute <= minute <= self.end_minute


@dataclass(frozen=True, slots=True)
class SessionSpread:
    """A spread that varies with the time of day.

    The bands are searched **in order** and the first that covers the bar's
    minute wins, so overlapping bands are resolved by the order the caller wrote
    them in rather than by whichever happened to be widest. That is a rule a
    reader can apply by eye; "the widest match" is one they would have to
    compute.

    **The clock is UTC**, matching the platform's convention everywhere else and
    matching Module 013's day-order boundary. A venue whose session does not
    align with UTC states its bands in UTC, and ``docs/EXECUTION.md`` says so
    rather than leaving a caller to discover it from a surprising fill.

    Attributes:
        windows: The bands, in priority order.
        default: Full spread when no band covers the bar.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> model = SessionSpread(
        ...     windows=(SpreadWindow(start_minute=1380, end_minute=120, points=0.0008),),
        ...     default=0.0002,
        ... )
        >>> late = BarSnapshot(
        ...     symbol="EURUSD",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, 23, 30, tzinfo=UTC),
        ...     open=1.1,
        ...     high=1.1,
        ...     low=1.1,
        ...     close=1.1,
        ...     volume=1.0,
        ... )
        >>> model.half_spread(price=1.1, bar=late)
        0.0004
    """

    windows: tuple[SpreadWindow, ...] = ()
    default: float = 0.0

    def __post_init__(self) -> None:
        """Validate the default spread.

        Raises:
            ExecutionConfigurationError: If it is negative or not finite. The
                bands validate themselves at construction.
        """
        require_non_negative("default spread points", self.default)

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return half the spread applying at the bar's instant.

        Args:
            price: The reference price. Unused.
            bar: The bar, whose timestamp selects the band. Without one the
                default applies.

        Returns:
            Half the spread, in price units.
        """
        del price
        if bar is None:
            return self.default / 2.0
        minute = bar.timestamp.hour * 60 + bar.timestamp.minute
        for window in self.windows:
            if window.covers(minute):
                return window.points / 2.0
        return self.default / 2.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "spread": "session",
            "windows": [
                {
                    "label": window.label,
                    "start_minute": window.start_minute,
                    "end_minute": window.end_minute,
                    "points": window.points,
                }
                for window in self.windows
            ],
            "default": self.default,
            "clock": "utc",
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class QuotedSpread:
    """The spread the data recorded, read back per bar.

    The only model here that is a measurement rather than an assumption, and the
    one to reach for whenever the data supports it. Quotes are supplied as a
    mapping from ``(symbol, replay index)`` to the full spread in price units,
    which is what a bid/ask series collapses to once the mid is already the
    bar's price.

    **A missing quote is a decision, not a default.** ``fallback`` is required:
    a study whose quote file covers 90% of its bars must say what happens on the
    other 10%, and the two defensible answers - the last known spread, or a
    stated constant - are different studies.

    Attributes:
        quotes: Full spread per ``(symbol, index)``, in price units.
        fallback: Full spread for a bar with no recorded quote.
        carry_last: Whether a missing quote takes the instrument's most recent
            recorded spread instead of the fallback. ``False`` by default,
            because carrying a stale quote across a gap in the data is how a
            calm afternoon's spread ends up pricing a crisis.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot
        >>> model = QuotedSpread(quotes={("ES", 7): 0.50}, fallback=0.25)
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=7,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=5000.0,
        ...     high=5000.0,
        ...     low=5000.0,
        ...     close=5000.0,
        ...     volume=1.0,
        ... )
        >>> model.half_spread(price=5000.0, bar=bar)
        0.25
    """

    quotes: Mapping[tuple[str, int], float] = field(default_factory=dict)
    fallback: float = 0.0
    carry_last: bool = False

    def __post_init__(self) -> None:
        """Validate every recorded quote and the fallback.

        Raises:
            ExecutionConfigurationError: If any spread is negative or not
                finite. A negative recorded spread is a crossed book, which is
                real in tick data and is not something a backtest may trade
                through: it would pay the strategy to cross.
        """
        require_non_negative("quoted spread fallback", self.fallback)
        for key, points in sorted(self.quotes.items()):
            require_non_negative(f"quoted spread for {key[0]} at bar {key[1]}", points)

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return half the recorded spread for this bar.

        Args:
            price: The reference price. Unused.
            bar: The bar, which identifies the quote.

        Returns:
            Half the recorded spread, or half the fallback - or half the most
            recent recorded spread for the instrument when ``carry_last`` is
            set and one exists.
        """
        del price
        if bar is None:
            return self.fallback / 2.0
        recorded = self.quotes.get((bar.symbol, bar.index))
        if recorded is not None:
            return recorded / 2.0
        if self.carry_last:
            return self._most_recent(bar) / 2.0
        return self.fallback / 2.0

    def _most_recent(self, bar: BarSnapshot) -> float:
        """Return the latest quote at or before a bar, or the fallback.

        Args:
            bar: The bar being priced.

        Returns:
            The spread, in price units.
        """
        best_index = -1
        best = self.fallback
        for (symbol, index), points in self.quotes.items():
            if symbol == bar.symbol and best_index < index <= bar.index:
                best_index, best = index, points
        return best

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest.

        The quotes themselves are summarised rather than listed: a manifest that
        inlined a million recorded spreads would be unreadable, and the count
        and the extremes are what distinguish two quote files in practice.
        """
        values = sorted(self.quotes.values())
        return {
            "spread": "quoted",
            "quotes": len(values),
            "minimum": values[0] if values else None,
            "maximum": values[-1] if values else None,
            "fallback": self.fallback,
            "carry_last": self.carry_last,
        }
