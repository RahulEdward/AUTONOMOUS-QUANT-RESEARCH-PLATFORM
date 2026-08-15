"""The :class:`Timeframe` value object.

A timeframe is written a dozen ways in this industry: ``M15``, ``15m``,
``15min``, ``PT15M``, ``900``. Every one of them appears in some vendor feed,
config file or CLI invocation the platform will meet. Parsing them at the
boundary into one comparable, hashable value object means that no downstream
code ever compares timeframe strings - which is how ``"1h"`` and ``"H1"``
become two different cache keys for the same data.

Timeframes are totally ordered by duration, which lets multi-timeframe code
say "every timeframe coarser than the signal timeframe" directly.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import ClassVar, Final

from aqrp.core.constants import SECONDS_PER_DAY, SECONDS_PER_HOUR, SECONDS_PER_MINUTE
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel

__all__ = ["Timeframe", "TimeframeUnit"]


class TimeframeUnit(enum.StrEnum):
    """The base unit of a timeframe."""

    SECOND = "s"
    MINUTE = "m"
    HOUR = "h"
    DAY = "d"
    WEEK = "w"
    MONTH = "mo"

    @property
    def seconds(self) -> int:
        """Return the nominal length of one unit in seconds.

        Note that ``MONTH`` is nominal - 30 days - because a calendar month has
        no fixed length. Monthly timeframes are therefore ordered and compared
        by this nominal value, while actual bar boundaries are always produced
        by the trading calendar, never by multiplying this number.
        """
        return _UNIT_SECONDS[self]


_UNIT_SECONDS: Final[dict[TimeframeUnit, int]] = {
    TimeframeUnit.SECOND: 1,
    TimeframeUnit.MINUTE: SECONDS_PER_MINUTE,
    TimeframeUnit.HOUR: SECONDS_PER_HOUR,
    TimeframeUnit.DAY: SECONDS_PER_DAY,
    TimeframeUnit.WEEK: 7 * SECONDS_PER_DAY,
    TimeframeUnit.MONTH: 30 * SECONDS_PER_DAY,
}

#: ``15m`` / ``15min`` / ``15 minutes`` - value first.
_SUFFIX_FORM: Final[re.Pattern[str]] = re.compile(
    r"^(?P<value>\d+)\s*(?P<unit>mo|months?|mins?|minutes?|secs?|seconds?|hours?|days?|weeks?|[smhdw])$",
    re.IGNORECASE,
)

#: ``M15`` / ``H4`` / ``D1`` - MetaTrader style, unit first.
_PREFIX_FORM: Final[re.Pattern[str]] = re.compile(r"^(?P<unit>MN|[SMHDW])(?P<value>\d+)$")

#: Maps every accepted spelling onto its canonical unit.
_UNIT_ALIASES: Final[dict[str, TimeframeUnit]] = {
    "s": TimeframeUnit.SECOND,
    "sec": TimeframeUnit.SECOND,
    "secs": TimeframeUnit.SECOND,
    "second": TimeframeUnit.SECOND,
    "seconds": TimeframeUnit.SECOND,
    "m": TimeframeUnit.MINUTE,
    "min": TimeframeUnit.MINUTE,
    "mins": TimeframeUnit.MINUTE,
    "minute": TimeframeUnit.MINUTE,
    "minutes": TimeframeUnit.MINUTE,
    "h": TimeframeUnit.HOUR,
    "hour": TimeframeUnit.HOUR,
    "hours": TimeframeUnit.HOUR,
    "d": TimeframeUnit.DAY,
    "day": TimeframeUnit.DAY,
    "days": TimeframeUnit.DAY,
    "w": TimeframeUnit.WEEK,
    "week": TimeframeUnit.WEEK,
    "weeks": TimeframeUnit.WEEK,
    "mo": TimeframeUnit.MONTH,
    "month": TimeframeUnit.MONTH,
    "months": TimeframeUnit.MONTH,
    "mn": TimeframeUnit.MONTH,
}


@dataclass(frozen=True, slots=True, order=False)
class Timeframe(DomainModel):
    """A bar interval, expressed as a multiple of a base unit.

    Attributes:
        value: How many units one bar spans. Must be positive.
        unit: The base unit.

    Example:
        >>> Timeframe.parse("M15")
        Timeframe(15m)
        >>> Timeframe.parse("1h").seconds
        3600
        >>> Timeframe.parse("4h") > Timeframe.parse("15m")
        True
        >>> Timeframe.parse("H4") == Timeframe.parse("4 hours")
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    value: int
    unit: TimeframeUnit

    def _validate(self) -> None:
        """Validate the interval.

        Raises:
            ValidationError: If the multiplier is not positive. A zero-length
                bar would divide by zero in every rate calculation downstream.
        """
        if self.value <= 0:
            message = "timeframe multiplier must be positive"
            raise ValidationError(message, context={"value": self.value, "unit": str(self.unit)})

    @classmethod
    def parse(cls, text: str | Timeframe) -> Timeframe:
        """Parse any accepted spelling of a timeframe.

        Accepted forms: ``15m``, ``15min``, ``15 minutes``, ``M15``, ``H4``,
        ``D1``, ``MN1``. Parsing is case-insensitive for the suffix form; the
        prefix form is case-sensitive because ``m15`` would be ambiguous
        against ``M15`` in vendors that use lowercase for months.

        Args:
            text: The timeframe to parse. Passing a :class:`Timeframe` returns
                it unchanged, so callers can accept "timeframe-like" input
                without branching.

        Returns:
            The parsed timeframe.

        Raises:
            ValidationError: If the text matches no accepted form.
        """
        if isinstance(text, Timeframe):
            return text

        candidate = text.strip()
        prefix = _PREFIX_FORM.match(candidate)
        if prefix:
            unit = _UNIT_ALIASES[prefix.group("unit").lower()]
            return cls(value=int(prefix.group("value")), unit=unit)

        suffix = _SUFFIX_FORM.match(candidate)
        if suffix:
            unit = _UNIT_ALIASES[suffix.group("unit").lower()]
            return cls(value=int(suffix.group("value")), unit=unit)

        message = "unrecognised timeframe"
        raise ValidationError(
            message,
            context={"value": text, "examples": ["15m", "M15", "1h", "H4", "D1", "MN1"]},
        )

    @property
    def seconds(self) -> int:
        """Return the nominal length of one bar in seconds."""
        return self.value * self.unit.seconds

    @property
    def is_intraday(self) -> bool:
        """Return whether bars are shorter than one day.

        Intraday series need session handling - gaps, half-days, overnight
        breaks - that daily and coarser series do not.
        """
        return self.seconds < SECONDS_PER_DAY

    @property
    def canonical(self) -> str:
        """Return the platform's canonical spelling, for example ``15m``.

        This is the form used in cache keys, artefact paths and report headers,
        so that one dataset is never stored twice under two spellings.
        """
        return f"{self.value}{self.unit.value}"

    def bars_per(self, other: Timeframe) -> float:
        """Return how many of these bars fit into one ``other`` bar.

        Args:
            other: The coarser timeframe.

        Returns:
            The ratio of nominal durations. Fractional results are meaningful -
            they say the two timeframes do not nest, which is exactly the
            condition a resampling routine must reject.

        Example:
            >>> Timeframe.parse("15m").bars_per(Timeframe.parse("1h"))
            4.0
        """
        return other.seconds / self.seconds

    def divides(self, other: Timeframe) -> bool:
        """Return whether this timeframe nests evenly inside ``other``.

        Args:
            other: The candidate coarser timeframe.

        Returns:
            ``True`` when ``other`` is an exact whole multiple of this
            timeframe, which is the precondition for aggregating without
            straddling a bar boundary.
        """
        return other.seconds % self.seconds == 0

    def __lt__(self, other: Timeframe) -> bool:
        """Order by nominal bar duration."""
        return self.seconds < other.seconds

    def __le__(self, other: Timeframe) -> bool:
        """Order by nominal bar duration."""
        return self.seconds <= other.seconds

    def __gt__(self, other: Timeframe) -> bool:
        """Order by nominal bar duration."""
        return self.seconds > other.seconds

    def __ge__(self, other: Timeframe) -> bool:
        """Order by nominal bar duration."""
        return self.seconds >= other.seconds

    def __str__(self) -> str:
        """Return the canonical spelling."""
        return self.canonical

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"Timeframe({self.canonical})"
