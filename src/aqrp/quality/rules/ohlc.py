"""OHLC integrity rules: is each bar internally coherent?

These check one bar at a time, against nothing but itself. That makes them the
only rules whose findings are certain: a high below a low is wrong for any
instrument, in any market, at any time, and no threshold or judgement is
involved. They are therefore **fatal**, and their confidence is 1.0.

The loader already rejects an impossible bar at decode time, so a file read
through :mod:`aqrp.data` should never produce one. These rules exist anyway, for
three reasons:

* data reaches the quality engine from places other than the loader - a
  database read, a plugin, a downstream transformation;
* a *repair* can introduce an impossibility, and the engine must be able to
  verify its own output;
* "the loader would have caught it" is an assumption, and an assumption checked
  once costs nothing while an assumption trusted costs a wrong result.

The flat-bar and constant-price rules are the exception: an unmoving price is
not *wrong*, it is *suspicious*. An illiquid instrument genuinely prints
identical bars; a broken feed prints identical bars too, and only the length of
the run distinguishes them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.quality.findings import FindingKind, Severity
from aqrp.quality.rules.base import BaseRule

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from aqrp.quality.findings import Finding
    from aqrp.quality.rules.base import RuleContext

__all__ = ["FlatnessRule", "OhlcIntegrityRule", "SpreadRule", "ohlc_rules"]


class OhlcIntegrityRule(BaseRule):
    """The four relationships every bar must satisfy.

    ``low <= open <= high``, ``low <= close <= high``, ``low <= high``, and
    every price above zero. All fatal, all certain.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> chunk = BarChunk.from_arrays(
        ...     [datetime(2026, 8, 3, h, tzinfo=UTC) for h in range(2)],
        ...     [1.0, 1.0],
        ...     [1.2, 0.5],
        ...     [0.9, 0.9],
        ...     [1.1, 1.1],
        ... )
        >>> context = RuleContext(
        ...     chunk=chunk, statistics=SeriesStatistics(), settings=RuleSettings()
        ... )
        >>> [(f.kind.value, f.count) for f in OhlcIntegrityRule().check(context)]
        [('inverted_range', 1), ('open_out_of_range', 1), ('close_out_of_range', 1)]
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("ohlc_integrity")

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Verify each bar's internal relationships.

        Args:
            context: The window.

        Returns:
            One finding per violated relationship.
        """
        chunk = context.chunk
        open_, high, low, close = chunk.open, chunk.high, chunk.low, chunk.close
        findings: list[Finding] = []

        checks = (
            (
                high < low,
                FindingKind.INVERTED_RANGE,
                "the high is below the low",
                "the bar is unrecoverable; drop it or reacquire the period",
                lambda index: {"high": float(high[index]), "low": float(low[index])},
            ),
            (
                (open_ < low) | (open_ > high),
                FindingKind.OPEN_OUT_OF_RANGE,
                "the open lies outside the bar's range",
                "clamp the open into [low, high], or drop the bar",
                lambda index: {
                    "open": float(open_[index]),
                    "low": float(low[index]),
                    "high": float(high[index]),
                },
            ),
            (
                (close < low) | (close > high),
                FindingKind.CLOSE_OUT_OF_RANGE,
                "the close lies outside the bar's range",
                "clamp the close into [low, high], or drop the bar",
                lambda index: {
                    "close": float(close[index]),
                    "low": float(low[index]),
                    "high": float(high[index]),
                },
            ),
            (
                (open_ <= 0) | (high <= 0) | (low <= 0) | (close <= 0),
                FindingKind.NON_POSITIVE_PRICE,
                "a price is zero or negative",
                "drop the bar; no instrument this platform handles quotes at or below zero",
                lambda index: {"low": float(low[index])},
            ),
        )

        for mask, kind, message, remedy, detail in checks:
            positions = np.flatnonzero(mask)
            if positions.size:
                findings.append(
                    self._populate(
                        self._finding(kind, Severity.FATAL, message, remedy=remedy),
                        context,
                        positions,
                        detail=detail,
                    )
                )

        return findings


class FlatnessRule(BaseRule):
    """Bars with no range, and runs of an unchanging price.

    Neither is *wrong*. An illiquid instrument genuinely prints a bar where the
    open, high, low and close are the same price, and a thin session genuinely
    produces a run of identical closes.

    What separates data from a fault is the **length of the run**. One flat bar
    is a quiet minute; two hundred consecutive identical closes is a feed that
    stopped updating and kept emitting. The threshold is configuration, and the
    finding carries a confidence below 1.0 to say so.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> stamps = [datetime(2026, 8, 3, h, tzinfo=UTC) for h in range(6)]
        >>> chunk = BarChunk.from_arrays(stamps, [1.0] * 6, [1.0] * 6, [1.0] * 6, [1.0] * 6)
        >>> settings = RuleSettings(constant_price_run=4)
        >>> context = RuleContext(chunk=chunk, statistics=SeriesStatistics(), settings=settings)
        >>> sorted(f.kind.value for f in FlatnessRule().check(context))
        ['constant_price', 'flat_bar']
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("flatness")

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for zero-range bars and unchanging closes.

        Args:
            context: The window.

        Returns:
            Up to two findings.
        """
        chunk = context.chunk
        findings: list[Finding] = []

        flat = np.flatnonzero(
            (chunk.high == chunk.low) & (chunk.open == chunk.close) & (chunk.open == chunk.high)
        )
        if flat.size:
            share = flat.size / len(chunk)
            # A handful of flat bars is a quiet market; a majority is a feed
            # that is not updating, so the severity follows the share.
            majority = 0.5
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.FLAT_BAR,
                        Severity.WARNING if share > majority else Severity.INFO,
                        f"{share:.1%} of bars have no range at all",
                        confidence=0.9,
                        remedy="confirm the instrument is genuinely this illiquid",
                    ),
                    context,
                    flat,
                    detail=lambda index: {"price": float(chunk.close[index])},
                )
            )

        runs = _run_starts(chunk.close, context.settings.constant_price_run)
        if runs.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.CONSTANT_PRICE,
                        Severity.WARNING,
                        f"runs of at least {context.settings.constant_price_run} "
                        "consecutive bars with an identical close",
                        confidence=0.8,
                        remedy="check whether the feed stalled over these periods",
                    ),
                    context,
                    runs,
                    detail=lambda index: {"price": float(chunk.close[index])},
                )
            )

        return findings


class SpreadRule(BaseRule):
    """Negative and abnormally wide spreads.

    Only runs when the source supplied a spread column. A **negative** spread is
    fatal and certain: an ask below a bid is impossible, and a backtest that
    crosses it earns money from nothing. An **abnormally wide** spread is a
    warning judged against the series' own distribution - a widening at a news
    release is real, and one twenty times the norm at 03:00 is a bad print.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
        >>> chunk = BarChunk.from_arrays(
        ...     [datetime(2026, 8, 3, h, tzinfo=UTC) for h in range(3)],
        ...     [1.0] * 3,
        ...     [1.2] * 3,
        ...     [0.9] * 3,
        ...     [1.1] * 3,
        ... )
        >>> context = RuleContext(
        ...     chunk=chunk,
        ...     statistics=SeriesStatistics(),
        ...     settings=RuleSettings(),
        ...     spread=np.array([1.0, -2.0, 1.0]),
        ... )
        >>> [(f.kind.value, f.count) for f in SpreadRule().check(context)]
        [('negative_spread', 1)]
    """

    def __init__(self) -> None:
        """Initialise the rule."""
        super().__init__("spread")

    def applies_to(self, context: RuleContext) -> tuple[bool, str]:
        """Return whether a spread column is available.

        Args:
            context: The window.

        Returns:
            ``(False, reason)`` when the source had no spread. Recorded rather
            than silently passing, because "no spread problems" and "spread was
            never checked" are different statements.
        """
        if not context.size:
            return False, "window is empty"
        if context.spread is None:
            return False, "source has no spread column"
        return True, ""

    def check(self, context: RuleContext) -> Sequence[Finding]:
        """Look for impossible and implausible spreads.

        Args:
            context: The window.

        Returns:
            Up to two findings.
        """
        spread = context.spread
        if spread is None or spread.size == 0:
            return []

        findings: list[Finding] = []

        negative = np.flatnonzero(spread < 0)
        if negative.size:
            findings.append(
                self._populate(
                    self._finding(
                        FindingKind.NEGATIVE_SPREAD,
                        Severity.FATAL,
                        "the ask is below the bid",
                        remedy="drop these bars; a crossed book is not tradeable data",
                    ),
                    context,
                    negative,
                    detail=lambda index: {"spread": float(spread[index])},
                )
            )

        finite = spread[np.isfinite(spread) & (spread >= 0)]
        minimum_for_distribution = 30
        if finite.size >= minimum_for_distribution:
            mean, deviation = float(finite.mean()), float(finite.std())
            if deviation > 0:
                threshold = mean + context.settings.spread_sigma * deviation
                wide = np.flatnonzero(spread > threshold)
                if wide.size:
                    findings.append(
                        self._populate(
                            self._finding(
                                FindingKind.ABNORMAL_SPREAD,
                                Severity.WARNING,
                                f"spreads more than {context.settings.spread_sigma:g} "
                                "standard deviations above this series' own mean",
                                confidence=0.7,
                                remedy="check these bars against a second source before "
                                "trusting fills across them",
                            ),
                            context,
                            wide,
                            detail=lambda index: {
                                "spread": float(spread[index]),
                                "mean": mean,
                                "sigma": round((float(spread[index]) - mean) / deviation, 2),
                            },
                        )
                    )

        return findings


def _run_starts(values: NDArray[np.float64], minimum: int) -> NDArray[np.intp]:
    """Return the first position of every run of identical values.

    Args:
        values: The column to scan.
        minimum: Run length at or above which a run is reported.

    Returns:
        Positions where a qualifying run begins.

    Computed by run-length encoding rather than by iterating: a hundred-million
    bar series has to be scanned once, and NumPy does it in one pass over
    contiguous memory.
    """
    if values.size < minimum or minimum < 1:
        return np.array([], dtype=np.intp)

    # Boundaries between runs, with sentinels so the first and last runs are
    # bounded like every other.
    changes = np.flatnonzero(values[1:] != values[:-1]) + 1
    boundaries = np.concatenate(
        [np.array([0], dtype=np.intp), changes, np.array([values.size], dtype=np.intp)]
    )
    lengths = np.diff(boundaries)
    return boundaries[:-1][lengths >= minimum].astype(np.intp)


def ohlc_rules() -> list[BaseRule]:
    """Return the OHLC integrity rules.

    Returns:
        The rules, integrity first: a bar that fails its own relationships
        makes every statistical judgement about it meaningless.
    """
    return [OhlcIntegrityRule(), FlatnessRule(), SpreadRule()]
