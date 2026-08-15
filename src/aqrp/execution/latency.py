"""How long an order takes to reach the market, in the only unit bar data has.

**The limitation is the design, so it is stated first.** A bar series records
four prices and a volume for an interval. It contains no path, no quote updates
and no sequence of events inside that interval. Nothing computed from it can
distinguish an order that reached the venue forty milliseconds after the bar
opened from one that reached it four hundred. A latency model that accepted a
duration in milliseconds and returned a fill price would therefore be inventing
precision the data does not contain - and the invented precision would look like
rigour.

So :class:`~aqrp.execution.protocols.LatencyModel` returns **whole bars**. A
delay of zero is Module 013's behaviour: the order trades on the first bar it is
live for. A delay of one means the order misses that bar entirely and trades on
the next. There is nothing in between, and the quantisation is visible in the
type rather than hidden inside an implementation.

**What follows from that, and is not obvious.** On a one-minute series a delay
of one bar is a minute, which is a plausible model of a slow retail route. On a
daily series the same delay is a *day*, which models nothing anyone experiences
and will move a result enormously. :class:`DurationLatency` exists to make that
arithmetic explicit: the caller states the delay and the bar's duration, the
model reports how many whole bars that is, and a sub-bar delay costs one whole
bar because rounding it down to zero would be the flattering direction.

A study on daily bars that wants realistic latency does not want this module; it
wants intraday data. That sentence is in ``docs/EXECUTION.md`` too.

**Interaction with time in force, which surprises people.** Module 013 expires
an immediate-or-cancel and a fill-or-kill order one bar after it becomes live.
Any non-zero latency therefore makes both unfillable - the order is expired
before the delay elapses. That is the correct outcome rather than a defect: an
immediate order that arrives late *is* cancelled. It is documented because a
caller who sets a latency and finds every IOC cancelled deserves to find the
reason here rather than by reading the engine.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.execution.checks import require_positive, require_whole

if TYPE_CHECKING:
    from datetime import timedelta

    from aqrp.engine.orders import WorkingOrder
    from aqrp.engine.specs import ExecutionContext

__all__ = ["DurationLatency", "FixedBarLatency", "ZeroLatency"]


@dataclass(frozen=True, slots=True)
class ZeroLatency:
    """An order trades on the first bar it is live for.

    Module 013's behaviour and this package's default. Honest for a study whose
    bars are long relative to any plausible routing delay - a daily rule is not
    meaningfully wrong about a two-hundred-millisecond delay - and a fiction for
    a rule on one-second bars.

    Example:
        >>> ZeroLatency().fingerprint()
        {'latency': 'zero', 'bars': 0}
    """

    def bars_delayed(self, *, order: WorkingOrder, context: ExecutionContext) -> int:
        """Return zero.

        Args:
            order: The working order. Unused.
            context: The bar and the policies. Unused.

        Returns:
            ``0``.
        """
        del order, context
        return 0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"latency": "zero", "bars": 0}


@dataclass(frozen=True, slots=True)
class FixedBarLatency:
    """Every order waits a stated whole number of bars.

    The delay is stated in the unit the model can honour, which is the point:
    a caller writing ``FixedBarLatency(bars=1)`` on a daily series can see that
    they have asked for a one-day delay.

    Attributes:
        bars: How many bars the order waits after becoming live.

    Example:
        >>> FixedBarLatency(bars=2).fingerprint()
        {'latency': 'fixed_bars', 'bars': 2}
    """

    bars: int = 0

    def __post_init__(self) -> None:
        """Validate the delay.

        Raises:
            ExecutionConfigurationError: If it is negative or not a whole
                number. A fractional bar is refused rather than rounded: the
                rounding is a decision, and :class:`DurationLatency` is where a
                caller makes it deliberately.
        """
        require_whole("latency bars", self.bars)

    def bars_delayed(self, *, order: WorkingOrder, context: ExecutionContext) -> int:
        """Return the configured delay.

        Args:
            order: The working order. Unused.
            context: The bar and the policies. Unused.

        Returns:
            The delay, in whole bars.
        """
        del order, context
        return self.bars

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"latency": "fixed_bars", "bars": self.bars}


@dataclass(frozen=True, slots=True, kw_only=True)
class DurationLatency:
    """A wall-clock delay, quantised to whole bars at construction.

    The bar's duration is **required**. The model could have inferred it from
    consecutive timestamps, and does not: a series with a session break, a
    holiday or a resampling artefact would then quietly change the delay
    mid-run, and a latency that varies with the calendar is not a latency model.
    Stating the duration makes the quantisation a number a reader can check.

    Any non-zero delay shorter than one bar costs **one whole bar**, rounded up.
    Rounding down would price a real delay at zero, which is the direction that
    flatters a strategy - and the direction this platform never defaults to. A
    caller who believes the delay is negligible at their bar size says so by
    using :class:`ZeroLatency`, which is a statement rather than a rounding.

    Attributes:
        delay: The wall-clock delay.
        bar_duration: How long one bar covers.

    Example:
        >>> from datetime import timedelta
        >>> model = DurationLatency(
        ...     delay=timedelta(milliseconds=250), bar_duration=timedelta(minutes=1)
        ... )
        >>> model.bars
        1
        >>> DurationLatency(delay=timedelta(minutes=3), bar_duration=timedelta(minutes=1)).bars
        3
        >>> DurationLatency(delay=timedelta(0), bar_duration=timedelta(minutes=1)).bars
        0
    """

    delay: timedelta
    bar_duration: timedelta

    def __post_init__(self) -> None:
        """Validate the durations.

        Raises:
            ExecutionConfigurationError: If the delay is negative or the bar
                duration is not positive.
        """
        seconds = self.delay.total_seconds()
        if seconds < 0 or not math.isfinite(seconds):
            from aqrp.execution.errors import (  # noqa: PLC0415 - local to the failure path
                ExecutionConfigurationError,
            )

            message = "a latency cannot be negative"
            raise ExecutionConfigurationError(
                message, context={"parameter": "delay", "value": repr(self.delay)}
            )
        require_positive("bar duration seconds", self.bar_duration.total_seconds())

    @property
    def bars(self) -> int:
        """Return the delay in whole bars, rounded up."""
        return math.ceil(self.delay.total_seconds() / self.bar_duration.total_seconds() - _EPSILON)

    def bars_delayed(self, *, order: WorkingOrder, context: ExecutionContext) -> int:
        """Return the quantised delay.

        Args:
            order: The working order. Unused.
            context: The bar and the policies. Unused.

        Returns:
            The delay, in whole bars.
        """
        del order, context
        return self.bars

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest.

        Both the stated delay and the bars it became are recorded. A manifest
        carrying only the quantised figure would lose the distinction between a
        caller who asked for one bar and one who asked for a millisecond on a
        daily series, and those are different studies with the same fills.
        """
        return {
            "latency": "duration",
            "delay_seconds": self.delay.total_seconds(),
            "bar_duration_seconds": self.bar_duration.total_seconds(),
            "bars": self.bars,
        }


#: Guards the ceiling against a delay that is an exact multiple of the bar and
#: lands a fraction above it in binary floating point - three minutes over a
#: one-minute bar must be three bars, not four.
_EPSILON = 1e-9
