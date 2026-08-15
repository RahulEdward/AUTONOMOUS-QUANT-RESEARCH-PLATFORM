"""How far below its best the portfolio has been, and for how long.

Drawdown is computed from the **equity curve** and from nothing else. It is not
a function of the trade count, of the losing streak, or of realised profit: a
portfolio holding one position that has halved is in a fifty per cent drawdown
having closed no trades at all, and a measure that waited for the trade would
report zero right up until the position was closed.

Four things are tracked, and the last two are the ones usually missing:

* **current** - how far below the running peak equity sits now, absolutely and
  as a fraction;
* **maximum** - the deepest the portfolio has been, with the peak and the trough
  that produced it;
* **peak-to-trough duration** - how long the decline took;
* **recovery duration** - how long regaining the old peak took, reported only
  when it has actually been observed. A portfolio still underwater at the end of
  a run has no recovery duration, and reporting the run's remaining length as
  one would understate every recovery in the sample.

**The peak only ever rises.** That is what makes drawdown a ratchet and what
makes a stale event dangerous: replaying an earlier equity point would leave the
peak where it was and report a drawdown that never happened. The event stream
refuses stale events for this reason, and the tracker never lowers a peak.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.portfolio.exposure import safe_ratio

if TYPE_CHECKING:
    from datetime import datetime, timedelta

__all__ = ["DrawdownReport", "DrawdownTracker"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DrawdownReport:
    """The portfolio's drawdown at one instant.

    Attributes:
        equity: Account worth now.
        peak_equity: Highest equity reached so far.
        peak_at: When that peak was reached, UTC.
        absolute: ``peak_equity - equity``, never negative.
        fraction: ``absolute / peak_equity`` in ``[0, 1]``.
        max_absolute: The deepest decline in currency units.
        max_fraction: The deepest decline as a fraction of its own peak.
        max_peak_at: The peak the deepest decline started from.
        max_trough_at: The trough the deepest decline reached.
        max_trough_equity: Equity at that trough.
        underwater_since: When the current uninterrupted decline began, or
            ``None`` when the portfolio is at a new peak.
        recovery: How long the deepest decline took to recover, or ``None``
            when it has not been recovered.

    Example:
        >>> from datetime import UTC, datetime
        >>> report = DrawdownReport(
        ...     equity=90.0,
        ...     peak_equity=100.0,
        ...     peak_at=datetime(2026, 1, 1, tzinfo=UTC),
        ...     max_fraction=0.1,
        ...     max_absolute=10.0,
        ... )
        >>> report.absolute
        10.0
        >>> report.fraction
        0.1
        >>> report.in_drawdown
        True
    """

    equity: float
    peak_equity: float
    peak_at: datetime
    max_absolute: float = 0.0
    max_fraction: float = 0.0
    max_peak_at: datetime | None = None
    max_trough_at: datetime | None = None
    max_trough_equity: float = 0.0
    underwater_since: datetime | None = None
    recovery: timedelta | None = None

    @property
    def absolute(self) -> float:
        """Return how far below the peak equity sits, in currency units."""
        return max(0.0, self.peak_equity - self.equity)

    @property
    def fraction(self) -> float:
        """Return how far below the peak equity sits, as a fraction.

        Returns:
            The fraction in ``[0, 1]``, or ``0.0`` when the peak is not
            positive. An account that has never been worth anything has no
            meaningful drawdown, and dividing by its peak would produce a number
            that looks like one.
        """
        return safe_ratio(self.absolute, self.peak_equity)

    @property
    def in_drawdown(self) -> bool:
        """Return whether the portfolio sits below its peak."""
        return self.absolute > 0

    @property
    def peak_to_trough(self) -> timedelta | None:
        """Return how long the deepest decline took.

        Returns:
            The interval from the peak to the trough of the deepest episode, or
            ``None`` when no decline has occurred.
        """
        if self.max_peak_at is None or self.max_trough_at is None:
            return None
        return self.max_trough_at - self.max_peak_at

    def to_dict(self) -> dict[str, object]:
        """Return the report as a JSON-serialisable mapping."""
        peak_to_trough = self.peak_to_trough
        return {
            "equity": self.equity,
            "peak_equity": self.peak_equity,
            "peak_at": self.peak_at.isoformat(),
            "absolute": self.absolute,
            "fraction": self.fraction,
            "max_absolute": self.max_absolute,
            "max_fraction": self.max_fraction,
            "max_peak_at": None if self.max_peak_at is None else self.max_peak_at.isoformat(),
            "max_trough_at": None if self.max_trough_at is None else self.max_trough_at.isoformat(),
            "max_trough_equity": self.max_trough_equity,
            "peak_to_trough_seconds": (
                None if peak_to_trough is None else peak_to_trough.total_seconds()
            ),
            "recovery_seconds": None if self.recovery is None else self.recovery.total_seconds(),
            "underwater_since": (
                None if self.underwater_since is None else self.underwater_since.isoformat()
            ),
        }


class DrawdownTracker:
    """Accumulates the equity curve's peaks and troughs, one point at a time.

    Holds five numbers and two instants rather than the curve, so a ten-million
    bar run costs the same as a ten-bar one. Every figure it reports is derived
    from what it has already seen, which is also what makes it impossible for it
    to use the future: there is no method that takes a series.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> start = datetime(2026, 1, 1, tzinfo=UTC)
        >>> tracker = DrawdownTracker(initial_equity=100.0, at=start)
        >>> tracker.observe(equity=120.0, at=start + timedelta(days=1))
        >>> tracker.observe(equity=90.0, at=start + timedelta(days=2))
        >>> report = tracker.report()
        >>> round(report.fraction, 4)
        0.25
        >>> report.peak_to_trough
        datetime.timedelta(days=1)
        >>> tracker.observe(equity=130.0, at=start + timedelta(days=4))
        >>> tracker.report().recovery
        datetime.timedelta(days=2)
        >>> tracker.report().in_drawdown
        False
    """

    __slots__ = (
        "_equity",
        "_last_at",
        "_max_absolute",
        "_max_fraction",
        "_max_peak_at",
        "_max_peak_equity",
        "_max_recovered",
        "_max_trough_at",
        "_max_trough_equity",
        "_peak_at",
        "_peak_equity",
        "_underwater_since",
    )

    def __init__(self, *, initial_equity: float, at: datetime) -> None:
        """Start tracking from an opening equity.

        Args:
            initial_equity: Equity at the start of the run.
            at: When the run started, UTC.
        """
        self._equity = initial_equity
        self._peak_equity = initial_equity
        self._peak_at = at
        self._last_at = at
        self._max_absolute = 0.0
        self._max_fraction = 0.0
        self._max_peak_equity = initial_equity
        self._max_peak_at: datetime | None = None
        self._max_trough_at: datetime | None = None
        self._max_trough_equity = initial_equity
        self._max_recovered: timedelta | None = None
        self._underwater_since: datetime | None = None

    @property
    def peak_equity(self) -> float:
        """Return the highest equity reached so far."""
        return self._peak_equity

    @property
    def equity(self) -> float:
        """Return the most recent equity observed."""
        return self._equity

    def observe(self, *, equity: float, at: datetime) -> None:
        """Fold one equity point into the running statistics.

        Args:
            equity: Account worth at this instant.
            at: The instant, UTC.

        A new high closes any open decline: if that decline was the deepest one
        and had not been recovered, its recovery duration is recorded now. A
        decline deeper than the previous maximum replaces it and starts its
        recovery unmeasured, which is the only honest state for an episode that
        has not ended.
        """
        self._equity = equity
        self._last_at = at

        if equity >= self._peak_equity:
            if (
                self._max_trough_at is not None
                and self._max_recovered is None
                and equity >= self._max_peak_equity
            ):
                self._max_recovered = at - self._max_trough_at
            self._peak_equity = equity
            self._peak_at = at
            self._underwater_since = None
            return

        if self._underwater_since is None:
            self._underwater_since = at

        absolute = self._peak_equity - equity
        fraction = safe_ratio(absolute, self._peak_equity)
        if fraction > self._max_fraction or (
            self._max_fraction == 0.0 and absolute > self._max_absolute
        ):
            self._max_fraction = fraction
            self._max_absolute = absolute
            self._max_peak_equity = self._peak_equity
            self._max_peak_at = self._peak_at
            self._max_trough_at = at
            self._max_trough_equity = equity
            self._max_recovered = None
        elif absolute > self._max_absolute:
            self._max_absolute = absolute

    def report(self) -> DrawdownReport:
        """Return the drawdown statistics as an immutable record.

        Returns:
            The report, which does not change when the tracker is advanced -
            snapshots that mutated afterwards would make a run's recorded
            history depend on when it was read.
        """
        return DrawdownReport(
            equity=self._equity,
            peak_equity=self._peak_equity,
            peak_at=self._peak_at,
            max_absolute=self._max_absolute,
            max_fraction=self._max_fraction,
            max_peak_at=self._max_peak_at,
            max_trough_at=self._max_trough_at,
            max_trough_equity=self._max_trough_equity,
            underwater_since=self._underwater_since,
            recovery=self._max_recovered,
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"DrawdownTracker(equity={self._equity:.2f}, peak={self._peak_equity:.2f}, "
            f"max_fraction={self._max_fraction:.4f})"
        )
