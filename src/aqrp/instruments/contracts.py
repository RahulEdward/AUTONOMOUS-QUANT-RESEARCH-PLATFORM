"""Futures contract identity and the expiration calendar.

A futures contract is not an instrument, it is one *delivery* of an instrument.
``ES`` is a thing a desk trades for a decade; ``ESZ26`` is a thing that exists
for a few months and then stops existing, and the difference is the whole
subject of this module.

**Expirations are rules, not a table.** The same argument
:mod:`aqrp.sessions.calendars` makes about holidays applies with more force
here: a table of expirations has an end, and a study that asks about the
December 2031 contract gets nothing from it. A rule answers. The three shapes
below cover every listed contract the platform ships a specification for:

:class:`NthWeekdayExpiry`
    The nth (or last) weekday of a month, optionally shifted by trading days.
    Equity index and currency futures: *the third Friday of the delivery month*.
:class:`DayOfMonthExpiry`
    A calendar day of a month, counted from the start or the end, then shifted
    by trading days. Energy and metals: *three business days before the 25th of
    the month preceding delivery*.
:class:`ExplicitExpiry`
    A stated date per delivery month. For a contract whose exchange changed the
    rule, and for the one case where a vendor's dates are authoritative and the
    rule is not worth reverse-engineering.

**Every rule is resolved against a trading calendar.** "Three business days
before" is meaningless without one, and a rule that fell back to weekdays would
be wrong on every expiry adjacent to a holiday - which is a large fraction of
them, because exchanges site expirations near month boundaries and month
boundaries attract holidays.

**A contract that has not expired yet is still a contract.** Nothing here
consults the wall clock, for the same reason
:class:`~aqrp.sessions.engine.SessionEngine` does not: an engine that read "now"
from the system would answer differently during a backtest than during a replay
of it.
"""

from __future__ import annotations

import calendar as _calendar
import enum
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.sessions.calendars import get_calendar

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    import numpy as np
    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.sessions.calendars import TradingCalendar

__all__ = [
    "MONTH_CODES",
    "QUARTERLY_MONTHS",
    "ContractMonth",
    "ContractQuotes",
    "ContractSeries",
    "ContractSpecification",
    "DayOfMonthExpiry",
    "DeliveryCycle",
    "ExpirationRule",
    "ExplicitExpiry",
    "FuturesContract",
    "NthWeekdayExpiry",
    "builtin_specifications",
    "expiration_calendar",
    "get_specification",
    "parse_contract_symbol",
    "register_specification",
    "supported_roots",
]

#: The exchange month codes, in calendar order. Universal across every venue
#: that lists futures, and old enough that ``I`` is skipped because it was
#: confusable with ``1`` on a paper ticket.
MONTH_CODES: Final[tuple[str, ...]] = (
    "F",  # January
    "G",  # February
    "H",  # March
    "J",  # April
    "K",  # May
    "M",  # June
    "N",  # July
    "Q",  # August
    "U",  # September
    "V",  # October
    "X",  # November
    "Z",  # December
)

#: Month numbers of the March quarterly cycle - the listed months for equity
#: index, currency and most interest-rate futures.
QUARTERLY_MONTHS: Final[tuple[int, ...]] = (3, 6, 9, 12)

#: Every month, for contracts listed monthly (energy, most metals).
_ALL_MONTHS: Final[tuple[int, ...]] = tuple(range(1, 13))

#: Matches ``ESZ26``, ``CLF2027`` and ``6EH6``: a root of letters and digits,
#: a month code, and a one, two or four digit year.
_SYMBOL_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(?P<root>[A-Z0-9]{1,4}?)(?P<code>[FGHJKMNQUVXZ])(?P<year>\d{1,4})$"
)

#: The century a one- or two-digit contract year is resolved into. Contract
#: symbols have carried two digits since the 1970s and the convention has never
#: been ambiguous in practice; four digits are accepted and preferred.
_CENTURY: Final[int] = 2000

#: A one-digit year is resolved within this many years of the reference year.
#: Single-digit codes are inherently ambiguous every decade, so the resolution
#: is stated rather than guessed - see :meth:`ContractMonth.parse`.
_DECADE: Final[int] = 10

#: Days in a week, for weekday arithmetic.
_DAYS_IN_WEEK: Final[int] = 7

#: Weekday names, Monday first. Written out rather than taken from
#: :data:`calendar.day_name`, which is locale-dependent: a rule description is
#: part of a recorded specification, and a record that reads differently on a
#: German-locale host is not a record.
_WEEKDAY_NAMES: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

#: Ordinal suffixes for the units digit, outside the teens.
_ORDINAL_SUFFIXES: Final[dict[int, str]] = {1: "st", 2: "nd", 3: "rd"}

#: The inclusive range of "tens" values that all take a "th" suffix.
_TEENS_START: Final[int] = 10
_TEENS_END: Final[int] = 20

#: The longest a calendar month can be, for validating a day-of-month rule.
_LONGEST_MONTH: Final[int] = 31

#: The shortest a delivery-month suffix can be: a month code and one digit.
_SHORTEST_SUFFIX: Final[int] = 2

#: Digit counts a contract year may be written with.
_LONG_YEAR_DIGITS: Final[int] = 4
_SHORT_YEAR_DIGITS: Final[int] = 2

#: The earliest year a contract may be dated. Electronic futures records do not
#: predate it, and a year below it is almost always a parsing error that would
#: otherwise produce a silently wrong expiration calendar.
_MINIMUM_YEAR: Final[int] = 1900


class DeliveryCycle(enum.StrEnum):
    """Which months of the year a contract root is listed in."""

    MONTHLY = "monthly"
    """Every month. Energy and most metals."""

    QUARTERLY = "quarterly"
    """March, June, September and December. Equity index, currencies, rates."""

    def months(self) -> tuple[int, ...]:
        """Return the listed month numbers.

        Returns:
            Month numbers from 1 to 12, in calendar order.

        Example:
            >>> DeliveryCycle.QUARTERLY.months()
            (3, 6, 9, 12)
        """
        return QUARTERLY_MONTHS if self is DeliveryCycle.QUARTERLY else _ALL_MONTHS


@dataclass(frozen=True, slots=True, order=True)
class ContractMonth:
    """A delivery month: the year and month a contract settles into.

    Ordered, so contracts sort into their natural sequence and "the next one" is
    a comparison rather than a lookup.

    Attributes:
        year: The four-digit delivery year.
        month: The delivery month, 1 to 12.

    Example:
        >>> december = ContractMonth(2026, 12)
        >>> december.code
        'Z'
        >>> december.suffix
        'Z26'
        >>> december.next_in((3, 6, 9, 12))
        ContractMonth(year=2027, month=3)
        >>> ContractMonth.parse("Z26")
        ContractMonth(year=2026, month=12)
    """

    year: int
    month: int

    def __post_init__(self) -> None:
        """Validate the delivery month.

        Raises:
            ValidationError: If the month is outside 1-12 or the year is
                implausible. A year below 1900 is a parsing accident rather than
                a contract, and accepting it produces an expiration calendar
                that is confidently wrong.
        """
        if not 1 <= self.month <= len(MONTH_CODES):
            message = "delivery month must be between 1 and 12"
            raise ValidationError(message, context={"month": self.month})
        if self.year < _MINIMUM_YEAR:
            message = "delivery year is implausible"
            raise ValidationError(message, context={"year": self.year})

    @property
    def code(self) -> str:
        """Return the exchange month code, ``F`` through ``Z``."""
        return MONTH_CODES[self.month - 1]

    @property
    def suffix(self) -> str:
        """Return the conventional two-digit symbol suffix, such as ``Z26``."""
        return f"{self.code}{self.year % 100:02d}"

    @property
    def long_suffix(self) -> str:
        """Return the unambiguous four-digit suffix, such as ``Z2026``."""
        return f"{self.code}{self.year:04d}"

    def first_day(self) -> date:
        """Return the first calendar day of the delivery month."""
        return date(self.year, self.month, 1)

    def last_day(self) -> date:
        """Return the last calendar day of the delivery month."""
        return date(self.year, self.month, _calendar.monthrange(self.year, self.month)[1])

    def shift(self, months: int) -> ContractMonth:
        """Return the delivery month a number of calendar months away.

        Args:
            months: How many months to move; negative moves backwards.

        Returns:
            The shifted month.

        Example:
            >>> ContractMonth(2026, 12).shift(1)
            ContractMonth(year=2027, month=1)
        """
        index = (self.year * len(MONTH_CODES)) + (self.month - 1) + months
        return ContractMonth(index // len(MONTH_CODES), (index % len(MONTH_CODES)) + 1)

    def next_in(self, cycle: Sequence[int]) -> ContractMonth:
        """Return the next listed delivery month in a cycle.

        Args:
            cycle: The listed month numbers, ascending.

        Returns:
            The earliest listed month strictly after this one.

        Raises:
            ValidationError: If the cycle is empty. A root with no listed months
                has no next contract, and returning this one would produce a
                roll calendar that never advances.
        """
        if not cycle:
            message = "delivery cycle must list at least one month"
            raise ValidationError(message, context={"month": str(self)})
        later = [month for month in cycle if month > self.month]
        if later:
            return ContractMonth(self.year, min(later))
        return ContractMonth(self.year + 1, min(cycle))

    @classmethod
    def parse(cls, text: str, *, reference_year: int | None = None) -> ContractMonth:
        """Parse a month code and year, such as ``Z26`` or ``Z2026``.

        Args:
            text: The suffix, with or without surrounding whitespace.
            reference_year: The year a single-digit code is resolved near. A
                one-digit year is ambiguous every decade, so the resolution is
                stated rather than guessed; defaults to 2020, which places the
                platform's own era in the current decade.

        Returns:
            The delivery month.

        Raises:
            ValidationError: If the text is not a month code followed by a year.

        Example:
            >>> ContractMonth.parse("H2027")
            ContractMonth(year=2027, month=3)
            >>> ContractMonth.parse("H7", reference_year=2026)
            ContractMonth(year=2027, month=3)
        """
        cleaned = text.strip().upper()
        if (
            len(cleaned) < _SHORTEST_SUFFIX
            or cleaned[0] not in MONTH_CODES
            or not cleaned[1:].isdigit()
        ):
            message = "expected a month code followed by a year"
            raise ValidationError(message, context={"text": text})
        return cls(
            _resolve_year(cleaned[1:], reference_year=reference_year),
            MONTH_CODES.index(cleaned[0]) + 1,
        )

    def __str__(self) -> str:
        """Return the conventional suffix."""
        return self.suffix


def _resolve_year(digits: str, *, reference_year: int | None) -> int:
    """Resolve a contract year written with one, two or four digits.

    Args:
        digits: The digits as written.
        reference_year: The year a one-digit code is resolved near.

    Returns:
        The four-digit year.

    Raises:
        ValidationError: If the digit count is not 1, 2 or 4. Three digits is
            never a contract year and is refused rather than padded, because
            every padding rule available produces a plausible wrong answer.
    """
    if len(digits) == _LONG_YEAR_DIGITS:
        return int(digits)
    if len(digits) == _SHORT_YEAR_DIGITS:
        return _CENTURY + int(digits)
    if len(digits) == 1:
        anchor = _CENTURY + 20 if reference_year is None else reference_year
        base = (anchor // _DECADE) * _DECADE + int(digits)
        return base if base >= anchor else base + _DECADE
    message = "a contract year must be written with one, two or four digits"
    raise ValidationError(message, context={"digits": digits})


@runtime_checkable
class ExpirationRule(Protocol):
    """How a delivery month becomes a last trading date.

    Implemented by the three rule shapes in this module and by anything a
    deployment writes. Structural rather than inherited, so a firm's own rule
    satisfies it without importing platform code - the same choice
    :mod:`aqrp.ports` makes and for the same reason.
    """

    def expiry_for(self, delivery: ContractMonth, calendar: TradingCalendar) -> date:
        """Return the last trading date of a delivery month.

        Args:
            delivery: The delivery month.
            calendar: The venue's trading calendar.

        Returns:
            The date, which must be a trading day on that calendar.
        """
        ...

    def describe(self) -> str:
        """Return the rule as a sentence, for the contract's own record."""
        ...


def _shift_trading_days(day: date, count: int, calendar: TradingCalendar) -> date:
    """Move a date by whole trading days.

    Args:
        day: The starting date, which need not itself be a trading day.
        count: How many trading days to move; negative moves backwards, zero
            snaps to the nearest trading day at or before ``day``.
        calendar: The venue's calendar.

    Returns:
        The resulting trading day.

    Snapping *backwards* on zero rather than forwards is deliberate: an
    expiration rule that landed on a holiday and moved forwards would put the
    last trading day after the settlement date, which is not a thing that
    happens.
    """
    current = day if calendar.is_trading_day(day) else calendar.previous_trading_day(day)
    step = calendar.next_trading_day if count > 0 else calendar.previous_trading_day
    for _ in range(abs(count)):
        current = step(current)
    return current


@dataclass(frozen=True, slots=True)
class NthWeekdayExpiry:
    """Expiry on the nth (or last) weekday of a month.

    The shape equity index, currency and rate futures use: *the third Friday of
    the delivery month*.

    Attributes:
        nth: Which occurrence, counting from 1. ``-1`` selects the last.
        weekday: The weekday, Monday ``0``.
        month_offset: Calendar months from the delivery month; ``-1`` reads
            "of the month preceding delivery".
        trading_days_before: Trading days to move back from the weekday. Zero
            still snaps onto a trading day.

    Example:
        >>> from aqrp.sessions.calendars import get_calendar
        >>> rule = NthWeekdayExpiry(nth=3, weekday=4)  # third Friday
        >>> rule.expiry_for(ContractMonth(2026, 12), get_calendar("CMES"))
        datetime.date(2026, 12, 18)
        >>> rule.describe()
        'the 3rd Friday of the delivery month'
    """

    nth: int = 3
    weekday: int = 4
    month_offset: int = 0
    trading_days_before: int = 0

    def __post_init__(self) -> None:
        """Validate the rule.

        Raises:
            ValidationError: If the occurrence is zero, the weekday is not a
                weekday index, or the shift is positive. A positive shift would
                place the last trading day *after* the rule's anchor, which no
                exchange does and which reads as a sign error.
        """
        if self.nth == 0:
            message = "occurrence must be 1 or greater, or -1 for the last"
            raise ValidationError(message, context={"nth": self.nth})
        if not 0 <= self.weekday < _DAYS_IN_WEEK:
            message = "weekday must be an index from 0 (Monday) to 6"
            raise ValidationError(message, context={"weekday": self.weekday})
        if self.trading_days_before < 0:
            message = "trading days before an expiry anchor must not be negative"
            raise ValidationError(
                message, context={"trading_days_before": self.trading_days_before}
            )

    def expiry_for(self, delivery: ContractMonth, calendar: TradingCalendar) -> date:
        """Return the last trading date of a delivery month.

        Args:
            delivery: The delivery month.
            calendar: The venue's trading calendar.

        Returns:
            The date, snapped onto a trading day.
        """
        month = delivery.shift(self.month_offset)
        anchor = (
            _last_weekday_in(month, self.weekday)
            if self.nth < 0
            else _nth_weekday_in(month, self.weekday, self.nth)
        )
        return _shift_trading_days(anchor, -self.trading_days_before, calendar)

    def describe(self) -> str:
        """Return the rule as a sentence."""
        which = "last" if self.nth < 0 else _ordinal(self.nth)
        weekday = _WEEKDAY_NAMES[self.weekday]
        month = _month_phrase(self.month_offset)
        shift = (
            ""
            if self.trading_days_before == 0
            else f", less {self.trading_days_before} trading day(s)"
        )
        return f"the {which} {weekday} of {month}{shift}"


@dataclass(frozen=True, slots=True)
class DayOfMonthExpiry:
    """Expiry a stated number of trading days before a calendar day of a month.

    The shape energy and metals contracts use: *three business days before the
    25th calendar day of the month preceding delivery*.

    Attributes:
        day: The calendar day of the month, counting from 1. Negative counts
            back from the end, so ``-1`` is the last calendar day.
        month_offset: Calendar months from the delivery month.
        trading_days_before: Trading days to move back from that day.

    Example:
        >>> from aqrp.sessions.calendars import get_calendar
        >>> crude = DayOfMonthExpiry(day=25, month_offset=-1, trading_days_before=3)
        >>> crude.expiry_for(ContractMonth(2027, 1), get_calendar("CMES"))
        datetime.date(2026, 12, 21)
    """

    day: int = -1
    month_offset: int = 0
    trading_days_before: int = 0

    def __post_init__(self) -> None:
        """Validate the rule.

        Raises:
            ValidationError: If the day is zero, out of range for any month, or
                the shift is negative.
        """
        if self.day == 0 or abs(self.day) > _LONGEST_MONTH:
            message = "day of month must be 1..31 or -1..-31"
            raise ValidationError(message, context={"day": self.day})
        if self.trading_days_before < 0:
            message = "trading days before an expiry anchor must not be negative"
            raise ValidationError(
                message, context={"trading_days_before": self.trading_days_before}
            )

    def expiry_for(self, delivery: ContractMonth, calendar: TradingCalendar) -> date:
        """Return the last trading date of a delivery month.

        Args:
            delivery: The delivery month.
            calendar: The venue's trading calendar.

        Returns:
            The date, snapped onto a trading day.
        """
        month = delivery.shift(self.month_offset)
        length = _calendar.monthrange(month.year, month.month)[1]
        number = self.day if self.day > 0 else length + 1 + self.day
        anchor = date(month.year, month.month, min(number, length))
        return _shift_trading_days(anchor, -self.trading_days_before, calendar)

    def describe(self) -> str:
        """Return the rule as a sentence."""
        where = _ordinal(self.day) if self.day > 0 else f"{_ordinal(-self.day)}-last"
        month = _month_phrase(self.month_offset)
        shift = (
            ""
            if self.trading_days_before == 0
            else f", less {self.trading_days_before} trading day(s)"
        )
        return f"the {where} calendar day of {month}{shift}"


@dataclass(frozen=True, slots=True)
class ExplicitExpiry:
    """Expiry read from a stated table of dates.

    For a root whose exchange changed the rule mid-history, and for the case
    where a vendor's dates are authoritative and reverse-engineering the rule
    would produce a worse answer than copying it.

    Attributes:
        dates: Delivery month to last trading date.
        fallback: A rule consulted for a month the table does not cover, or
            ``None`` to refuse. Refusing is the default because a table with a
            silent gap produces contracts whose expiry is missing rather than
            wrong, and missing is far easier to notice.

    Example:
        >>> from datetime import date
        >>> from aqrp.sessions.calendars import get_calendar
        >>> table = ExplicitExpiry({ContractMonth(2026, 12): date(2026, 12, 18)})
        >>> table.expiry_for(ContractMonth(2026, 12), get_calendar("CMES"))
        datetime.date(2026, 12, 18)
    """

    dates: Mapping[ContractMonth, date]
    fallback: ExpirationRule | None = None

    def expiry_for(self, delivery: ContractMonth, calendar: TradingCalendar) -> date:
        """Return the last trading date of a delivery month.

        Args:
            delivery: The delivery month.
            calendar: The venue's trading calendar, used only by the fallback.

        Returns:
            The stated date, or the fallback's answer.

        Raises:
            NotFoundError: If the month is absent and there is no fallback.
        """
        stated = self.dates.get(delivery)
        if stated is not None:
            return stated
        if self.fallback is not None:
            return self.fallback.expiry_for(delivery, calendar)
        message = "no expiration is stated for this delivery month"
        raise NotFoundError(message, context={"delivery": str(delivery)})

    def describe(self) -> str:
        """Return the rule as a sentence."""
        tail = "" if self.fallback is None else f", falling back to {self.fallback.describe()}"
        return f"a stated table of {len(self.dates)} expiration date(s){tail}"


def _nth_weekday_in(month: ContractMonth, weekday: int, nth: int) -> date:
    """Return the nth occurrence of a weekday in a month.

    Args:
        month: The month.
        weekday: The weekday, Monday 0.
        nth: The occurrence, counting from 1.

    Returns:
        The date.

    Raises:
        ValidationError: If the month has no such occurrence. A fifth Friday
            exists in some months and not others, so asking for one is a
            question with a real answer of "there is none".
    """
    first = month.first_day()
    offset = (weekday - first.weekday()) % _DAYS_IN_WEEK
    day = first + timedelta(days=offset + (nth - 1) * _DAYS_IN_WEEK)
    if day.month != month.month:
        message = "the month has no such weekday occurrence"
        raise ValidationError(
            message, context={"month": str(month), "weekday": weekday, "nth": nth}
        )
    return day


def _last_weekday_in(month: ContractMonth, weekday: int) -> date:
    """Return the final occurrence of a weekday in a month.

    Args:
        month: The month.
        weekday: The weekday, Monday 0.

    Returns:
        The date.
    """
    last = month.last_day()
    return last - timedelta(days=(last.weekday() - weekday) % _DAYS_IN_WEEK)


def _ordinal(number: int) -> str:
    """Return an English ordinal such as ``3rd``.

    Args:
        number: A positive integer.

    Returns:
        The ordinal.
    """
    tens = number % 100
    if _TEENS_START <= tens <= _TEENS_END:
        return f"{number}th"
    return f"{number}{_ORDINAL_SUFFIXES.get(number % 10, 'th')}"


def _month_phrase(offset: int) -> str:
    """Return a phrase naming a month relative to delivery.

    Args:
        offset: Calendar months from the delivery month.

    Returns:
        The phrase.
    """
    if offset == 0:
        return "the delivery month"
    if offset < 0:
        plural = "" if offset == -1 else "s"
        return f"the month {-offset} month{plural} before delivery"
    plural = "" if offset == 1 else "s"
    return f"the month {offset} month{plural} after delivery"


@dataclass(frozen=True, slots=True)
class ContractSpecification:
    """Everything needed to enumerate a root's contracts.

    Attributes:
        root: The exchange root symbol, such as ``ES``.
        name: Human-readable name.
        exchange: Venue code, for the record.
        calendar: Trading-calendar code the expiration rules resolve against.
        cycle: Which months of the year the root is listed in.
        expiry: How a delivery month becomes a last trading date.
        first_notice: How a delivery month becomes a first notice date, or
            ``None`` for a cash-settled contract, which has none. The
            distinction matters: a physically settled contract must be rolled
            *before* first notice, and a roll rule that ignored it would deliver
            crude oil to a research desk.
        tick_size: Minimum price increment, for the record.
        contract_size: Units per contract, for the record.
        currency: Quote currency.
        notes: What this specification deliberately does not cover.

    Example:
        >>> spec = get_specification("ES")
        >>> spec.cycle.months()
        (3, 6, 9, 12)
        >>> spec.expiry.describe()
        'the 3rd Friday of the delivery month'
        >>> spec.is_physically_settled
        False
    """

    root: str
    name: str
    exchange: str
    calendar: str
    cycle: DeliveryCycle
    expiry: ExpirationRule
    first_notice: ExpirationRule | None = None
    tick_size: float = 0.0
    contract_size: float = 1.0
    currency: str = "USD"
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the specification.

        Raises:
            ValidationError: If the root is empty or the tick size is negative.
        """
        if not self.root.strip():
            message = "a contract specification needs a root symbol"
            raise ValidationError(message, context={"name": self.name})
        if self.tick_size < 0:
            message = "tick size must not be negative"
            raise ValidationError(message, context={"root": self.root})

    @property
    def is_physically_settled(self) -> bool:
        """Return whether the contract has a first notice date."""
        return self.first_notice is not None

    def trading_calendar(self) -> TradingCalendar:
        """Return the venue calendar this specification resolves against.

        Returns:
            The calendar.

        Raises:
            NotFoundError: If the calendar code is not registered.
        """
        return get_calendar(self.calendar)

    def contract_for(self, delivery: ContractMonth) -> FuturesContract:
        """Build one contract from its delivery month.

        Args:
            delivery: The delivery month.

        Returns:
            The contract, with its expiration and notice dates resolved.

        Raises:
            ValidationError: If the month is not in the root's listed cycle.
                Building an unlisted contract would put a series in a roll
                calendar that no exchange ever quoted.
        """
        if delivery.month not in self.cycle.months():
            message = "the delivery month is not listed for this root"
            raise ValidationError(
                message,
                context={
                    "root": self.root,
                    "delivery": str(delivery),
                    "cycle": list(self.cycle.months()),
                },
            )
        venue = self.trading_calendar()
        return FuturesContract(
            root=self.root,
            delivery=delivery,
            last_trade=self.expiry.expiry_for(delivery, venue),
            first_notice=(
                None if self.first_notice is None else self.first_notice.expiry_for(delivery, venue)
            ),
            exchange=self.exchange,
            calendar=self.calendar,
        )

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field that changes which contracts are produced.
        """
        return {
            "root": self.root,
            "name": self.name,
            "exchange": self.exchange,
            "calendar": self.calendar,
            "cycle": self.cycle.value,
            "expiry": self.expiry.describe(),
            "first_notice": None if self.first_notice is None else self.first_notice.describe(),
            "tick_size": self.tick_size,
            "contract_size": self.contract_size,
            "currency": self.currency,
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True, order=True)
class FuturesContract:
    """One delivery of a futures root, with its dates resolved.

    Ordered by delivery month first, so a sequence of contracts sorts into the
    order a continuous series stitches them in.

    Attributes:
        delivery: The delivery month.
        root: The exchange root symbol.
        last_trade: The final date the contract trades.
        first_notice: The first date delivery may be assigned, or ``None`` for a
            cash-settled contract.
        exchange: Venue code.
        calendar: Trading-calendar code its dates were resolved against.

    Example:
        >>> contract = get_specification("ES").contract_for(ContractMonth(2026, 12))
        >>> contract.symbol
        'ESZ26'
        >>> contract.last_trade
        datetime.date(2026, 12, 18)
        >>> contract.is_expired_on(date(2026, 12, 19))
        True
    """

    delivery: ContractMonth
    root: str
    last_trade: date
    first_notice: date | None = None
    exchange: str = ""
    calendar: str = ""

    def __post_init__(self) -> None:
        """Validate the contract's dates.

        Raises:
            ValidationError: If the root is empty, or if first notice falls
                after the last trading day. That ordering is impossible - a
                contract cannot start assigning delivery after it has stopped
                trading - and a specification producing it has its two rules
                swapped, which otherwise shows up as a roll calendar that rolls
                into expired contracts.
        """
        if not self.root.strip():
            message = "a futures contract needs a root symbol"
            raise ValidationError(message, context={"delivery": str(self.delivery)})
        if self.first_notice is not None and self.first_notice > self.last_trade:
            message = "first notice date falls after the last trading day"
            raise ValidationError(
                message,
                context={
                    "root": self.root,
                    "delivery": str(self.delivery),
                    "first_notice": self.first_notice.isoformat(),
                    "last_trade": self.last_trade.isoformat(),
                },
            )

    @property
    def symbol(self) -> str:
        """Return the conventional symbol, such as ``ESZ26``."""
        return f"{self.root}{self.delivery.suffix}"

    @property
    def long_symbol(self) -> str:
        """Return the unambiguous four-digit-year symbol, such as ``ESZ2026``."""
        return f"{self.root}{self.delivery.long_suffix}"

    @property
    def roll_deadline(self) -> date:
        """Return the last date a position may be held without risking delivery.

        Returns:
            The first notice date when the contract is physically settled,
            otherwise the last trading day. This is the date every roll rule is
            measured backwards from, so that one rule expression works for both
            kinds of contract.
        """
        return self.first_notice if self.first_notice is not None else self.last_trade

    def is_expired_on(self, day: date) -> bool:
        """Return whether the contract has stopped trading by a date.

        Args:
            day: The date to test.

        Returns:
            ``True`` when ``day`` is after the last trading day.
        """
        return day > self.last_trade

    def describe(self) -> dict[str, Any]:
        """Return the contract as a JSON-ready mapping.

        Returns:
            The symbol, delivery month and every resolved date.
        """
        return {
            "symbol": self.symbol,
            "root": self.root,
            "delivery": str(self.delivery),
            "last_trade": self.last_trade.isoformat(),
            "first_notice": None if self.first_notice is None else self.first_notice.isoformat(),
            "roll_deadline": self.roll_deadline.isoformat(),
            "exchange": self.exchange,
            "calendar": self.calendar,
        }

    def __str__(self) -> str:
        """Return the conventional symbol."""
        return self.symbol


@dataclass(frozen=True, slots=True)
class ContractSeries:
    """An ordered run of contracts for one root: the expiration calendar.

    Attributes:
        root: The root symbol.
        contracts: The contracts, ascending by delivery month.

    Example:
        >>> series = expiration_calendar("ES", 2026, 2026)
        >>> len(series)
        4
        >>> series.front_on(date(2026, 6, 30)).symbol
        'ESU26'
    """

    root: str
    contracts: tuple[FuturesContract, ...]

    def __post_init__(self) -> None:
        """Validate the series.

        Raises:
            ValidationError: If a contract belongs to another root, or if the
                contracts are not strictly ascending by delivery month. An
                unordered series makes "the front month" a question about list
                position rather than about time, which is the kind of bug that
                only shows up in the one study that reads it backwards.
        """
        for contract in self.contracts:
            if contract.root != self.root:
                message = "a contract in the series belongs to another root"
                raise ValidationError(
                    message, context={"series": self.root, "contract": contract.symbol}
                )
        deliveries = [contract.delivery for contract in self.contracts]
        if deliveries != sorted(set(deliveries)):
            message = "contracts must be strictly ascending by delivery month"
            raise ValidationError(
                message, context={"root": self.root, "count": len(self.contracts)}
            )

    def __len__(self) -> int:
        """Return how many contracts the series holds."""
        return len(self.contracts)

    def __iter__(self) -> Iterator[FuturesContract]:
        """Iterate the contracts in delivery order."""
        return iter(self.contracts)

    def by_symbol(self) -> dict[str, FuturesContract]:
        """Return the contracts keyed by symbol.

        Returns:
            Symbol to contract, in delivery order.
        """
        return {contract.symbol: contract for contract in self.contracts}

    def get(self, symbol: str) -> FuturesContract:
        """Return one contract by symbol.

        Args:
            symbol: The contract symbol, such as ``ESZ26``.

        Returns:
            The contract.

        Raises:
            NotFoundError: If the series does not hold it.
        """
        found = self.by_symbol().get(symbol.strip().upper())
        if found is None:
            message = "the series holds no such contract"
            raise NotFoundError(message, context={"root": self.root, "symbol": symbol})
        return found

    def unexpired_on(self, day: date) -> tuple[FuturesContract, ...]:
        """Return the contracts still trading on a date, nearest first.

        Args:
            day: The date.

        Returns:
            The contracts whose last trading day is on or after ``day``.
        """
        return tuple(contract for contract in self.contracts if not contract.is_expired_on(day))

    def front_on(self, day: date, *, depth: int = 0) -> FuturesContract:
        """Return the nth-nearest unexpired contract on a date.

        Args:
            day: The date.
            depth: ``0`` for the front month, ``1`` for the back month, and so
                on.

        Returns:
            The contract.

        Raises:
            ValidationError: If the depth is negative.
            NotFoundError: If the series does not reach that far past the date.
                Refused rather than clamped to the last contract: a continuous
                series that silently stopped advancing would repeat its final
                contract forever and look like an instrument that stopped
                moving.
        """
        if depth < 0:
            message = "contract depth must not be negative"
            raise ValidationError(message, context={"depth": depth})
        live = self.unexpired_on(day)
        if len(live) <= depth:
            message = "the series holds no contract at that depth on this date"
            raise NotFoundError(
                message,
                context={"root": self.root, "date": day.isoformat(), "depth": depth},
            )
        return live[depth]

    def describe(self) -> dict[str, Any]:
        """Return the series as a JSON-ready mapping.

        Returns:
            The root, the count, the span and every contract.
        """
        return {
            "root": self.root,
            "count": len(self.contracts),
            "first": self.contracts[0].symbol if self.contracts else None,
            "last": self.contracts[-1].symbol if self.contracts else None,
            "contracts": [contract.describe() for contract in self.contracts],
        }


def expiration_calendar(
    root: str | ContractSpecification,
    first_year: int,
    last_year: int,
) -> ContractSeries:
    """Enumerate a root's contracts over a range of delivery years.

    Args:
        root: The root symbol, or a specification for a root the platform does
            not ship.
        first_year: First delivery year, inclusive.
        last_year: Last delivery year, inclusive.

    Returns:
        The series, ascending by delivery month.

    Raises:
        NotFoundError: If a root symbol is not one the platform ships.
        ValidationError: If the year range is inverted.

    Example:
        >>> series = expiration_calendar("CL", 2026, 2026)
        >>> len(series)
        12
        >>> series.contracts[0].symbol
        'CLF26'
    """
    if last_year < first_year:
        message = "the last delivery year precedes the first"
        raise ValidationError(message, context={"first_year": first_year, "last_year": last_year})
    spec = get_specification(root) if isinstance(root, str) else root
    contracts = [
        spec.contract_for(ContractMonth(year, month))
        for year in range(first_year, last_year + 1)
        for month in spec.cycle.months()
    ]
    return ContractSeries(root=spec.root, contracts=tuple(contracts))


def parse_contract_symbol(
    symbol: str, *, reference_year: int | None = None
) -> tuple[str, ContractMonth]:
    """Split a contract symbol into its root and delivery month.

    Args:
        symbol: The symbol, such as ``ESZ26`` or ``CLF2027``.
        reference_year: The year a single-digit year code is resolved near.

    Returns:
        The root and the delivery month.

    Raises:
        ValidationError: If the symbol does not have the shape of a contract.

    Example:
        >>> parse_contract_symbol("ESZ26")
        ('ES', ContractMonth(year=2026, month=12))
    """
    match = _SYMBOL_PATTERN.match(symbol.strip().upper())
    if match is None:
        message = "not a futures contract symbol"
        raise ValidationError(message, context={"symbol": symbol})
    return (
        match["root"],
        ContractMonth(
            _resolve_year(match["year"], reference_year=reference_year),
            MONTH_CODES.index(match["code"]) + 1,
        ),
    )


# ------------------------------------------------------------------------------
# Built-in specifications
#
# Six roots across four venues, chosen to exercise every rule shape rather than
# to be a complete listing: quarterly and monthly cycles, cash and physical
# settlement, and expirations anchored on a weekday, on a calendar day and on a
# month end. A deployment registers its own with `register_specification`.
# Every one states in its notes what it does not model.
# ------------------------------------------------------------------------------

_THIRD_FRIDAY: Final[NthWeekdayExpiry] = NthWeekdayExpiry(nth=3, weekday=4)


def _builtin() -> dict[str, ContractSpecification]:
    """Build the shipped specifications.

    Returns:
        Root symbol to specification.
    """
    specs = (
        ContractSpecification(
            root="ES",
            name="E-mini S&P 500",
            exchange="CME",
            calendar="CMES",
            cycle=DeliveryCycle.QUARTERLY,
            expiry=_THIRD_FRIDAY,
            tick_size=0.25,
            contract_size=50.0,
            notes=(
                (
                    "Cash settled against the special opening quotation on the "
                    "expiration morning; the platform models the last trading day "
                    "only, not the settlement mechanics."
                ),
            ),
        ),
        ContractSpecification(
            root="NQ",
            name="E-mini Nasdaq 100",
            exchange="CME",
            calendar="CMES",
            cycle=DeliveryCycle.QUARTERLY,
            expiry=_THIRD_FRIDAY,
            tick_size=0.25,
            contract_size=20.0,
            notes=("Cash settled; see ES.",),
        ),
        ContractSpecification(
            root="6E",
            name="Euro FX",
            exchange="CME",
            calendar="CMES",
            cycle=DeliveryCycle.QUARTERLY,
            expiry=NthWeekdayExpiry(nth=3, weekday=2, trading_days_before=2),
            tick_size=0.00005,
            contract_size=125_000.0,
            currency="USD",
            notes=(
                (
                    "Two business days before the third Wednesday. Physically "
                    "deliverable in practice, but delivery is by currency transfer "
                    "and carries no notice period, so none is modelled."
                ),
            ),
        ),
        ContractSpecification(
            root="CL",
            name="Light Sweet Crude Oil",
            exchange="NYMEX",
            calendar="CMES",
            cycle=DeliveryCycle.MONTHLY,
            expiry=DayOfMonthExpiry(day=25, month_offset=-1, trading_days_before=3),
            first_notice=DayOfMonthExpiry(day=25, month_offset=-1, trading_days_before=3),
            tick_size=0.01,
            contract_size=1_000.0,
            notes=(
                (
                    "Physically settled. First notice is modelled as the last "
                    "trading day, which is the conservative reading: the exchange's "
                    "notice period begins the business day after, so a roll on or "
                    "before this date cannot be assigned delivery."
                ),
            ),
        ),
        ContractSpecification(
            root="GC",
            name="Gold",
            exchange="COMEX",
            calendar="CMES",
            cycle=DeliveryCycle.MONTHLY,
            expiry=DayOfMonthExpiry(day=-1, trading_days_before=2),
            first_notice=DayOfMonthExpiry(day=-1, month_offset=-1, trading_days_before=0),
            tick_size=0.1,
            contract_size=100.0,
            notes=(
                (
                    "Physically settled, and the one root here where first notice "
                    "falls a whole month before the last trading day - which is why "
                    "a roll rule measured from expiry rather than from the roll "
                    "deadline would take delivery of gold."
                ),
            ),
        ),
        ContractSpecification(
            root="ZN",
            name="10-Year US Treasury Note",
            exchange="CBOT",
            calendar="CMES",
            cycle=DeliveryCycle.QUARTERLY,
            expiry=DayOfMonthExpiry(day=-1, trading_days_before=7),
            first_notice=DayOfMonthExpiry(day=-1, month_offset=-1, trading_days_before=1),
            tick_size=0.015625,
            contract_size=100_000.0,
            notes=(
                (
                    "Physically settled against a basket of deliverable notes. The "
                    "platform models the dates only; conversion factors and the "
                    "cheapest-to-deliver calculation are not in scope."
                ),
            ),
        ),
    )
    return {spec.root: spec for spec in specs}


_SPECIFICATIONS: Final[dict[str, ContractSpecification]] = _builtin()


def builtin_specifications() -> tuple[ContractSpecification, ...]:
    """Return every shipped contract specification, ordered by root.

    Returns:
        The specifications.

    Example:
        >>> [spec.root for spec in builtin_specifications()]
        ['6E', 'CL', 'ES', 'GC', 'NQ', 'ZN']
    """
    return tuple(_SPECIFICATIONS[root] for root in sorted(_SPECIFICATIONS))


def supported_roots() -> tuple[str, ...]:
    """Return the root symbols the platform ships specifications for.

    Returns:
        The roots, sorted.
    """
    return tuple(sorted(_SPECIFICATIONS))


def get_specification(root: str) -> ContractSpecification:
    """Return a shipped specification by root symbol.

    Args:
        root: The root, case-insensitive.

    Returns:
        The specification.

    Raises:
        NotFoundError: If no specification is registered for the root. Naming
            the supported set in the error is what turns a typo into a
            one-second fix.
    """
    found = _SPECIFICATIONS.get(root.strip().upper())
    if found is None:
        message = "no contract specification is registered for this root"
        raise NotFoundError(message, context={"root": root, "supported": list(supported_roots())})
    return found


def register_specification(spec: ContractSpecification, *, replace: bool = False) -> None:
    """Register a contract specification for a root the platform does not ship.

    Args:
        spec: The specification.
        replace: Whether to overwrite an existing entry.

    Raises:
        ValidationError: If the root is taken and ``replace`` is false. Silently
            overwriting would let a plugin change what every study in the
            process means by ``CL``.
    """
    root = spec.root.strip().upper()
    if root in _SPECIFICATIONS and not replace:
        message = "a contract specification is already registered for this root"
        raise ValidationError(message, context={"root": root})
    _SPECIFICATIONS[root] = spec


@dataclass(frozen=True, slots=True)
class ContractQuotes:
    """One contract's own price history, as the roll detector consumes it.

    Attributes:
        contract: The contract these bars belong to.
        chunk: Its bars, ascending in time.
        open_interest: Open interest per bar, or ``None`` when the vendor does
            not report it. Kept alongside rather than inside
            :class:`~aqrp.domain.chunks.BarChunk` for the reason ADR-0012 gives
            about auxiliary columns: extending a completed module's domain type
            is a public API change for every consumer of it.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> contract = get_specification("ES").contract_for(ContractMonth(2026, 12))
        >>> quotes = ContractQuotes(
        ...     contract=contract,
        ...     chunk=BarChunk.from_arrays(
        ...         np.array(["2026-09-01"], dtype="datetime64[ns]"),
        ...         [1.0],
        ...         [1.0],
        ...         [1.0],
        ...         [1.0],
        ...         [10.0],
        ...     ),
        ... )
        >>> len(quotes)
        1
    """

    contract: FuturesContract
    chunk: BarChunk
    open_interest: NDArray[np.float64] | None = None

    def __post_init__(self) -> None:
        """Validate the alignment of the auxiliary column.

        Raises:
            ValidationError: If open interest is present and does not have one
                value per bar. A misaligned auxiliary column shifts the roll
                trigger by however many rows it is out, and the resulting roll
                calendar is plausible.
        """
        if self.open_interest is not None and len(self.open_interest) != len(self.chunk):
            message = "open interest must have one value per bar"
            raise ValidationError(
                message,
                context={
                    "contract": self.contract.symbol,
                    "bars": len(self.chunk),
                    "open_interest": len(self.open_interest),
                },
            )

    def __len__(self) -> int:
        """Return how many bars the contract has."""
        return len(self.chunk)
