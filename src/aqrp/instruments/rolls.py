"""Deciding when a continuous futures series stops using one contract.

Every continuous series is a fiction, and the roll rule is the fiction's only
interesting parameter. Roll on volume and a series follows where the trading is;
roll a fixed number of days before expiry and it follows a schedule; roll on
open interest and it follows where the *positions* are, which is the same thing
one to three days later. The three disagree by days, the days carry returns, and
a study that does not record which rule produced its series cannot be repeated.

So a roll is a *recorded event*, not a computation performed on the way past::

    calendar = detect_rolls(quotes, RollRule(trigger=RollTrigger.OPEN_INTEREST))
    calendar.events[0].trigger  # what actually fired, not what was asked for
    calendar.statistics().summary()  # and how the rule behaved over the history

**A roll rule always has a deadline.** Whatever the trigger, no roll may happen
after the contract's :attr:`~aqrp.instruments.contracts.FuturesContract.roll_deadline`
less the rule's buffer - which is the first notice date for a physically settled
contract and the last trading day for a cash-settled one. A liquidity trigger
that never fires is a real case (a thin back month on a holiday-shortened week),
and without the deadline it produces a series that holds crude oil into
delivery. When the deadline is what fired, the event says so.

**A trigger must be confirmed.** One day of higher volume in the back month is
noise; three consecutive days is a roll. ``confirmation_days`` is the parameter,
it defaults to one so the shipped behaviour is the literal one, and every real
deployment raises it.

**The detector never invents an overlap.** Two contracts can only be compared on
the bars they both have. Where a vendor's back-month history starts late - which
is normal, because a contract that has not been listed has no prices - the
comparison starts where the data does, and the event records how many bars the
decision was made from.
"""

from __future__ import annotations

import enum
import statistics as _statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.instruments.adjustment import (
    AdjustmentFactor,
    AdjustmentMethod,
    AdjustmentSeries,
    difference_factor,
    ratio_factor,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date

    from numpy.typing import NDArray

    from aqrp.instruments.contracts import ContractQuotes, FuturesContract
    from aqrp.sessions.calendars import TradingCalendar

__all__ = [
    "RollCalendar",
    "RollEvent",
    "RollRule",
    "RollStatistics",
    "RollTrigger",
    "detect_rolls",
]

#: Bars either contract must contribute before a liquidity trigger is trusted.
#: Below this, "the back month traded more" is a statement about one thin
#: session rather than about where the market has moved.
_MINIMUM_OVERLAP: Final[int] = 2

#: Days per year, for annualising a roll count in the statistics.
_DAYS_PER_YEAR: Final[float] = 365.25


class RollTrigger(enum.StrEnum):
    """What causes a series to move to the next contract.

    Used both as the *request* on a :class:`RollRule` and as the *outcome* on a
    :class:`RollEvent`. They differ whenever the requested trigger did not fire
    before the deadline, and keeping one vocabulary for both is what makes that
    difference visible in a report rather than inferable from a date.
    """

    VOLUME = "volume"
    """The next contract trades more than the front one. The earliest of the
    liquidity triggers and the noisiest: volume leads open interest by one to
    three days, and single-day crossovers are common."""

    OPEN_INTEREST = "open_interest"
    """The next contract holds more open positions than the front one. The
    trigger an execution desk actually uses, because it measures where the risk
    is rather than where the turnover is. Needs a vendor that reports open
    interest; when none does, this is the request that most often falls through
    to the deadline."""

    VOLUME_AND_OPEN_INTEREST = "volume_and_open_interest"
    """Both of the above, on the same bar. The most conservative liquidity
    trigger, and the one least likely to be dragged early by a single
    block trade."""

    CALENDAR_DAYS = "calendar_days"
    """A fixed number of calendar days before the roll deadline. Reproducible
    without any volume data at all, which is why it is the trigger a
    specification uses when it must be stated in a document."""

    TRADING_DAYS = "trading_days"
    """A fixed number of *trading* days before the roll deadline. The same idea
    as :attr:`CALENDAR_DAYS` but stable across holidays - five calendar days
    before Christmas is two trading days, and a rule expressed in calendar days
    rolls in a different market state every December."""

    FIRST_NOTICE = "first_notice"
    """On the roll deadline itself: first notice for a physically settled
    contract, last trading day for a cash-settled one. The latest legitimate
    roll, and the one that maximises the front month's liquidity at the cost of
    all of its margin for error."""

    AUTOMATIC = "automatic"
    """Use open interest where the data supports it, volume where it does not,
    and the trading-day distance where neither is present. Never appears as an
    outcome - an event always records the trigger that actually fired."""

    DEADLINE = "deadline"
    """No requested trigger fired in time and the deadline forced the roll. An
    outcome only. A calendar in which most events carry it is a calendar whose
    rule is not doing anything, which is worth seeing at a glance."""

    @property
    def needs_volume(self) -> bool:
        """Return whether the trigger reads the volume column."""
        return self in {RollTrigger.VOLUME, RollTrigger.VOLUME_AND_OPEN_INTEREST}

    @property
    def needs_open_interest(self) -> bool:
        """Return whether the trigger reads open interest."""
        return self in {RollTrigger.OPEN_INTEREST, RollTrigger.VOLUME_AND_OPEN_INTEREST}

    @property
    def is_liquidity(self) -> bool:
        """Return whether the trigger is driven by the market rather than a date."""
        return self.needs_volume or self.needs_open_interest


@dataclass(frozen=True, slots=True)
class RollRule:
    """Everything about a roll policy, stated once and recorded.

    Attributes:
        trigger: What causes the roll.
        depth: Which contract the series follows: ``0`` is the front month,
            ``1`` the back month. A back-month series rolls on the *front*
            month's schedule, one contract further along, which is what keeps
            the two series in step.
        offset_days: Days before the roll deadline, for the date triggers.
        confirmation_days: Consecutive bars a liquidity trigger must hold before
            it fires. One reproduces the literal rule; three is what stops a
            single block trade from moving a whole series.
        buffer_days: Trading days before the roll deadline past which no roll
            may happen, whatever the trigger says. The safety margin between a
            research series and a delivery notice.
        method: How the price discontinuity at each roll is corrected.
        calendar: Trading-calendar code the trading-day arithmetic resolves
            against, or the empty string to take it from each contract.

    Example:
        >>> rule = RollRule(trigger=RollTrigger.TRADING_DAYS, offset_days=5)
        >>> rule.describe()["trigger"]
        'trading_days'
        >>> RollRule(trigger=RollTrigger.VOLUME, confirmation_days=3).confirmation_days
        3
    """

    trigger: RollTrigger = RollTrigger.AUTOMATIC
    depth: int = 0
    offset_days: int = 5
    confirmation_days: int = 1
    buffer_days: int = 1
    method: AdjustmentMethod = AdjustmentMethod.BACKWARD_DIFFERENCE
    calendar: str = ""

    def __post_init__(self) -> None:
        """Validate the rule.

        Raises:
            ValidationError: If any count is negative, if the confirmation
                window is not positive, or if a forward adjustment method is
                requested. A forward-adjusted continuous series is produced by
                calling :meth:`~aqrp.instruments.adjustment.AdjustmentSeries.forward`
                on the result, not by detecting different rolls; accepting it
                here would imply the roll *dates* depend on the adjustment
                method, which they do not.
        """
        for name, value in (
            ("depth", self.depth),
            ("offset_days", self.offset_days),
            ("buffer_days", self.buffer_days),
        ):
            if value < 0:
                message = "roll rule counts must not be negative"
                raise ValidationError(message, context={name: value})
        if self.confirmation_days < 1:
            message = "a liquidity trigger must be confirmed on at least one bar"
            raise ValidationError(message, context={"confirmation_days": self.confirmation_days})
        if self.method.is_forward:
            message = "detect rolls with a backward method and call forward() on the result"
            raise ValidationError(message, context={"method": self.method.value})

    def describe(self) -> dict[str, Any]:
        """Return the rule as a JSON-ready mapping.

        Returns:
            Every field that changes which dates the series rolls on.
        """
        return {
            "trigger": self.trigger.value,
            "depth": self.depth,
            "offset_days": self.offset_days,
            "confirmation_days": self.confirmation_days,
            "buffer_days": self.buffer_days,
            "method": self.method.value,
            "calendar": self.calendar,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        where = "front month" if self.depth == 0 else f"depth {self.depth}"
        return (
            f"{self.trigger.value} roll on the {where}, "
            f"offset {self.offset_days}d, confirmed over {self.confirmation_days} bar(s), "
            f"{self.method.value}"
        )


@dataclass(frozen=True, slots=True)
class RollEvent:
    """One transition from one contract to the next.

    Attributes:
        outgoing: The contract the series stops using.
        incoming: The contract it starts using.
        last_old: Opening instant of the final bar taken from ``outgoing``.
        first_new: Opening instant of the first bar taken from ``incoming``.
            This is the adjustment factor's effective instant, so every bar
            strictly before it - which is every bar of every earlier contract -
            is corrected.
        old_price: ``outgoing``'s close on the last bar both contracts share.
        new_price: ``incoming``'s close on that same bar. The two are compared
            on one instant rather than across the boundary, because a gap
            measured across two different instants also contains a day of
            market movement.
        trigger: What actually fired.
        overlap_bars: How many bars the two contracts shared. A decision made
            from two bars is a different kind of claim from one made from forty,
            and the number is recorded so a reader can tell them apart.
        days_to_deadline: Calendar days from the roll to the outgoing contract's
            roll deadline. Negative would mean the roll happened too late, which
            :func:`detect_rolls` cannot produce.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.instruments.contracts import ContractMonth, get_specification
        >>> spec = get_specification("ES")
        >>> event = RollEvent(
        ...     outgoing=spec.contract_for(ContractMonth(2026, 3)),
        ...     incoming=spec.contract_for(ContractMonth(2026, 6)),
        ...     last_old=datetime(2026, 3, 12, tzinfo=UTC),
        ...     first_new=datetime(2026, 3, 13, tzinfo=UTC),
        ...     old_price=4000.0,
        ...     new_price=4020.0,
        ...     trigger=RollTrigger.VOLUME,
        ...     overlap_bars=30,
        ...     days_to_deadline=8,
        ... )
        >>> event.gap
        20.0
        >>> round(event.ratio, 6)
        1.005
    """

    outgoing: FuturesContract
    incoming: FuturesContract
    last_old: datetime
    first_new: datetime
    old_price: float
    new_price: float
    trigger: RollTrigger
    overlap_bars: int
    days_to_deadline: int

    def __post_init__(self) -> None:
        """Validate the event.

        Raises:
            ValidationError: If the incoming contract does not deliver after the
                outgoing one, if the instants are not ordered, or if either
                price is not strictly positive. A roll into an earlier delivery
                month is a sorting bug, and it produces a continuous series that
                travels backwards through the curve.
        """
        if self.incoming.delivery <= self.outgoing.delivery:
            message = "a roll must move to a later delivery month"
            raise ValidationError(
                message,
                context={"outgoing": self.outgoing.symbol, "incoming": self.incoming.symbol},
            )
        if self.first_new <= self.last_old:
            message = "the incoming contract's first bar must follow the outgoing one's last"
            raise ValidationError(
                message,
                context={
                    "last_old": self.last_old.isoformat(),
                    "first_new": self.first_new.isoformat(),
                },
            )
        for name, value in (("old_price", self.old_price), ("new_price", self.new_price)):
            if not np.isfinite(value) or value <= 0:
                message = "roll prices must be finite and strictly positive"
                raise ValidationError(message, context={name: value})

    @property
    def gap(self) -> float:
        """Return the absolute price difference at the roll, new less old."""
        return self.new_price - self.old_price

    @property
    def ratio(self) -> float:
        """Return the price ratio at the roll, new over old."""
        return self.new_price / self.old_price

    @property
    def roll_date(self) -> date:
        """Return the calendar date of the first bar on the new contract, in UTC."""
        return self.first_new.astimezone(UTC).date()

    def factor(self, method: AdjustmentMethod) -> AdjustmentFactor | None:
        """Return the adjustment factor that closes this roll's gap.

        Args:
            method: Which arithmetic to use.

        Returns:
            An :class:`~aqrp.instruments.adjustment.AdjustmentFactor` effective
            at :attr:`first_new`, or ``None`` when the method adjusts nothing.

        Raises:
            ValidationError: If a forward method is passed. Direction belongs to
                the series, not to a factor; see
                :meth:`~aqrp.instruments.adjustment.AdjustmentSeries.forward`.
        """
        if method.is_forward:
            message = "a roll factor is built with a backward method; re-anchor the series after"
            raise ValidationError(message, context={"method": method.value})
        if not method.adjusts:
            return None
        reason = f"roll {self.outgoing.symbol} to {self.incoming.symbol} ({self.trigger.value})"
        build = ratio_factor if method.is_ratio else difference_factor
        return build(
            self.first_new,
            before=self.old_price,
            after=self.new_price,
            reason=reason,
            source=self.incoming.symbol,
        )

    def describe(self) -> dict[str, Any]:
        """Return the event as a JSON-ready mapping.

        Returns:
            Both symbols, both instants, both prices and the derived measures.
        """
        return {
            "outgoing": self.outgoing.symbol,
            "incoming": self.incoming.symbol,
            "last_old": self.last_old.isoformat(),
            "first_new": self.first_new.isoformat(),
            "roll_date": self.roll_date.isoformat(),
            "old_price": self.old_price,
            "new_price": self.new_price,
            "gap": self.gap,
            "ratio": self.ratio,
            "trigger": self.trigger.value,
            "overlap_bars": self.overlap_bars,
            "days_to_deadline": self.days_to_deadline,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.roll_date.isoformat()} {self.outgoing.symbol} -> {self.incoming.symbol} "
            f"gap {self.gap:+.4g} ({self.trigger.value}, "
            f"{self.days_to_deadline}d before deadline)"
        )


@dataclass(frozen=True, slots=True)
class RollStatistics:
    """How a roll rule behaved over a history.

    The diagnostic that says whether a rule is doing what it was chosen for. A
    volume rule whose events are three quarters ``deadline`` is a volume rule in
    name only, and the number that reveals it is here rather than in a chart
    nobody produced.

    Attributes:
        events: How many rolls occurred.
        triggers: How many events each outcome accounts for.
        mean_days_to_deadline: Average calendar days between roll and deadline.
        median_days_to_deadline: The median of the same, which is the number to
            read when one holiday-shortened week skews the mean.
        earliest_days_to_deadline: The largest margin observed.
        latest_days_to_deadline: The smallest margin observed - the number that
            says how close the rule came to a delivery notice.
        mean_absolute_gap: Average absolute price gap closed at a roll.
        largest_absolute_gap: The worst single gap.
        total_absolute_gap: The sum, which is how far a difference-adjusted
            series' oldest bar has been displaced from its printed price.
        mean_overlap_bars: Average number of shared bars a decision was made
            from.
        rolls_per_year: Events divided by the history's length in years, which
            should land near the contract cycle's own frequency and is a
            one-number check that no roll was missed.
    """

    events: int
    triggers: dict[str, int]
    mean_days_to_deadline: float
    median_days_to_deadline: float
    earliest_days_to_deadline: int
    latest_days_to_deadline: int
    mean_absolute_gap: float
    largest_absolute_gap: float
    total_absolute_gap: float
    mean_overlap_bars: float
    rolls_per_year: float

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        return (
            f"{self.events} roll(s), {self.rolls_per_year:.1f}/year; "
            f"median {self.median_days_to_deadline:.0f}d before deadline "
            f"(closest {self.latest_days_to_deadline}d); "
            f"mean |gap| {self.mean_absolute_gap:.4g}, total {self.total_absolute_gap:.4g}"
        )

    def describe(self) -> dict[str, Any]:
        """Return the statistics as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "events": self.events,
            "triggers": dict(self.triggers),
            "mean_days_to_deadline": self.mean_days_to_deadline,
            "median_days_to_deadline": self.median_days_to_deadline,
            "earliest_days_to_deadline": self.earliest_days_to_deadline,
            "latest_days_to_deadline": self.latest_days_to_deadline,
            "mean_absolute_gap": self.mean_absolute_gap,
            "largest_absolute_gap": self.largest_absolute_gap,
            "total_absolute_gap": self.total_absolute_gap,
            "mean_overlap_bars": self.mean_overlap_bars,
            "rolls_per_year": self.rolls_per_year,
        }


@dataclass(frozen=True, slots=True)
class RollCalendar:
    """The recorded sequence of rolls for one root under one rule.

    Attributes:
        root: The root symbol.
        rule: The rule that produced the events.
        events: The rolls, ascending in time.
        contracts: Every contract the series uses, in the order it uses them.

    Example:
        >>> calendar = RollCalendar(root="ES", rule=RollRule(), events=(), contracts=())
        >>> calendar.statistics().events
        0
    """

    root: str
    rule: RollRule
    events: tuple[RollEvent, ...]
    contracts: tuple[FuturesContract, ...]

    def __post_init__(self) -> None:
        """Validate the calendar.

        Raises:
            ValidationError: If the events are not in ascending time order, or
                if consecutive events do not chain - one event's incoming
                contract must be the next one's outgoing contract. A calendar
                with a break in the chain describes a series that teleports
                between contracts, and the resulting adjustment series closes
                gaps that were never opened.
        """
        for earlier, later in zip(self.events, self.events[1:], strict=False):
            if later.first_new <= earlier.first_new:
                message = "roll events must be in ascending time order"
                raise ValidationError(
                    message,
                    context={"root": self.root, "at": later.first_new.isoformat()},
                )
            if later.outgoing != earlier.incoming:
                message = "roll events must chain: each rolls out of the previous one's target"
                raise ValidationError(
                    message,
                    context={
                        "root": self.root,
                        "expected": earlier.incoming.symbol,
                        "found": later.outgoing.symbol,
                    },
                )

    def __len__(self) -> int:
        """Return how many rolls the calendar holds."""
        return len(self.events)

    def contract_at(self, moment: datetime) -> FuturesContract | None:
        """Return the contract the series uses at an instant.

        Args:
            moment: The instant.

        Returns:
            The contract, or ``None`` when the calendar names none - either
            because it holds no contracts at all, or because ``moment`` precedes
            the first bar the series was built from.
        """
        if not self.contracts:
            return None
        current = self.contracts[0]
        for event in self.events:
            if moment >= event.first_new:
                current = event.incoming
        return current

    def adjustment(self, method: AdjustmentMethod | None = None) -> AdjustmentSeries:
        """Return the adjustment series that makes the stitched history gapless.

        Args:
            method: Override the rule's method; ``None`` uses it.

        Returns:
            One factor per roll, effective at each roll's first new bar.

        Example:
            >>> RollCalendar("ES", RollRule(), (), ()).adjustment().method.value
            'backward_difference'
        """
        chosen = self.rule.method if method is None else method
        factors = [event.factor(chosen) for event in self.events]
        return AdjustmentSeries.of(
            [factor for factor in factors if factor is not None], method=chosen
        )

    def statistics(self) -> RollStatistics:
        """Measure how the rule behaved.

        Returns:
            The statistics, all zero when the calendar holds no events.
        """
        if not self.events:
            return RollStatistics(
                events=0,
                triggers={},
                mean_days_to_deadline=0.0,
                median_days_to_deadline=0.0,
                earliest_days_to_deadline=0,
                latest_days_to_deadline=0,
                mean_absolute_gap=0.0,
                largest_absolute_gap=0.0,
                total_absolute_gap=0.0,
                mean_overlap_bars=0.0,
                rolls_per_year=0.0,
            )

        margins = [event.days_to_deadline for event in self.events]
        gaps = [abs(event.gap) for event in self.events]
        overlaps = [event.overlap_bars for event in self.events]
        triggers: dict[str, int] = {}
        for event in self.events:
            triggers[event.trigger.value] = triggers.get(event.trigger.value, 0) + 1

        span_days = (self.events[-1].first_new - self.events[0].first_new).days
        years = max(span_days, 1) / _DAYS_PER_YEAR
        return RollStatistics(
            events=len(self.events),
            triggers=dict(sorted(triggers.items())),
            mean_days_to_deadline=_statistics.fmean(margins),
            median_days_to_deadline=float(_statistics.median(margins)),
            earliest_days_to_deadline=max(margins),
            latest_days_to_deadline=min(margins),
            mean_absolute_gap=_statistics.fmean(gaps),
            largest_absolute_gap=max(gaps),
            total_absolute_gap=float(sum(gaps)),
            mean_overlap_bars=_statistics.fmean(overlaps),
            rolls_per_year=len(self.events) / years,
        )

    def describe(self) -> dict[str, Any]:
        """Return the calendar as a JSON-ready mapping.

        Returns:
            The root, the rule, the statistics and every event.
        """
        return {
            "root": self.root,
            "rule": self.rule.describe(),
            "contracts": [contract.symbol for contract in self.contracts],
            "statistics": self.statistics().describe(),
            "events": [event.describe() for event in self.events],
        }

    def lines(self) -> list[str]:
        """Return the calendar as human-readable lines.

        Returns:
            One line per event, preceded by the rule and followed by the
            statistics. What ``aqrp instruments rolls`` prints.
        """
        return [
            f"roll calendar for {self.root}: {self.rule}",
            *[f"  {event}" for event in self.events],
            f"  {self.statistics().summary()}",
        ]


# ------------------------------------------------------------------------------
# Detection
# ------------------------------------------------------------------------------


def detect_rolls(
    quotes: Sequence[ContractQuotes],
    rule: RollRule | None = None,
    *,
    calendar: TradingCalendar | None = None,
) -> RollCalendar:
    """Work out when a continuous series moves between contracts.

    Args:
        quotes: One entry per contract, in any order. Each carries the
            contract's own bars and, where the vendor reports it, its open
            interest.
        rule: The roll policy; the automatic trigger with the shipped defaults
            when ``None``.
        calendar: The trading calendar the trading-day arithmetic resolves
            against. ``None`` takes each contract's own.

    Returns:
        The roll calendar, whose events chain from the earliest contract to the
        latest.

    Raises:
        ValidationError: If two entries describe the same contract, if the
            entries name more than one root, or if a contract's bars are not
            time-ordered. Each is a data-assembly mistake that would otherwise
            produce a calendar that is internally consistent and wrong.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.instruments.contracts import ContractMonth, ContractQuotes, get_specification
        >>> spec = get_specification("ES")
        >>> days = np.arange(
        ...     np.datetime64("2026-02-20", "ns"),
        ...     np.datetime64("2026-03-20", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> def series(level, volume):
        ...     flat = np.full(len(days), float(level))
        ...     return BarChunk.from_arrays(days, flat, flat, flat, flat, volume)
        >>> front = np.where(np.arange(len(days)) < 15, 900.0, 100.0)
        >>> back = np.where(np.arange(len(days)) < 15, 100.0, 900.0)
        >>> calendar = detect_rolls(
        ...     [
        ...         ContractQuotes(spec.contract_for(ContractMonth(2026, 3)), series(4000, front)),
        ...         ContractQuotes(spec.contract_for(ContractMonth(2026, 6)), series(4020, back)),
        ...     ],
        ...     RollRule(trigger=RollTrigger.VOLUME),
        ... )
        >>> len(calendar)
        1
        >>> calendar.events[0].trigger.value
        'volume'
        >>> calendar.events[0].gap
        20.0
    """
    policy = RollRule() if rule is None else rule
    ordered = _validated(quotes)
    if len(ordered) <= policy.depth + 1:
        return RollCalendar(
            root=ordered[0].contract.root if ordered else "",
            rule=policy,
            events=(),
            contracts=tuple(entry.contract for entry in ordered[policy.depth :]),
        )

    used: list[FuturesContract] = [ordered[policy.depth].contract]
    events: list[RollEvent] = []
    for index in range(len(ordered) - 1 - policy.depth):
        # The trigger is read on the FRONT pair and the series moves the pair
        # `depth` contracts along. A back-month series rolls on the front
        # month's schedule: the back month's own volume crossover happens a
        # quarter later, so a depth-1 series driven by its own liquidity would
        # hold a contract that had already become the front month.
        event = _roll_between(
            signal=(ordered[index], ordered[index + 1]),
            series=(ordered[index + policy.depth], ordered[index + 1 + policy.depth]),
            rule=policy,
            calendar=calendar,
        )
        if event is None or (events and event.first_new <= events[-1].first_new):
            continue
        events.append(event)
        used.append(event.incoming)

    return RollCalendar(
        root=ordered[0].contract.root,
        rule=policy,
        events=tuple(events),
        contracts=tuple(used),
    )


def _validated(quotes: Sequence[ContractQuotes]) -> list[ContractQuotes]:
    """Check the input and return it in delivery order.

    Args:
        quotes: The per-contract series.

    Returns:
        The entries, ascending by delivery month.

    Raises:
        ValidationError: If the entries name more than one root, repeat a
            contract, or hold unordered bars.
    """
    entries = list(quotes)
    if not entries:
        return entries

    roots = {entry.contract.root for entry in entries}
    if len(roots) > 1:
        message = "every contract in a roll detection must share one root"
        raise ValidationError(message, context={"roots": sorted(roots)})

    symbols = [entry.contract.symbol for entry in entries]
    if len(set(symbols)) != len(symbols):
        message = "a contract appears more than once"
        raise ValidationError(message, context={"symbols": sorted(symbols)})

    for entry in entries:
        if not entry.chunk.is_sorted:
            message = "a contract's bars are not in time order"
            raise ValidationError(message, context={"contract": entry.contract.symbol})

    return sorted(entries, key=lambda entry: entry.contract.delivery)


def _roll_between(
    *,
    signal: tuple[ContractQuotes, ContractQuotes],
    series: tuple[ContractQuotes, ContractQuotes],
    rule: RollRule,
    calendar: TradingCalendar | None,
) -> RollEvent | None:
    """Find the roll between two consecutive contracts.

    Args:
        signal: The front pair the trigger is read from.
        series: The pair the continuous series actually moves between. Equal to
            ``signal`` for a front-month series.
        rule: The roll policy.
        calendar: The trading calendar, or ``None`` to take the contract's own.

    Returns:
        The event, or ``None`` when the pair shares no usable bar - in which
        case the series has no data to roll on, which is a gap in the input
        rather than a failure of the rule.
    """
    front_old, front_new = signal
    old, new = series
    shared, front_old_rows, front_new_rows = _shared_bars(front_old, front_new)
    if shared.shape[0] == 0:
        return None

    deadline = _deadline_index(shared, front_old.contract, rule, calendar)
    if deadline < 0:
        return None

    fired = _trigger_index(
        front_old, front_new, front_old_rows, front_new_rows, rule, deadline, calendar
    )
    moment, trigger = (
        (shared[deadline], RollTrigger.DEADLINE)
        if fired is None
        else (shared[fired], _resolved(front_old, front_new, rule))
    )

    last_old_row = _last_at_or_before(old, moment)
    first_new_row = _first_after(new, moment)
    if last_old_row is None or first_new_row is None:
        return None
    comparison_row = _last_at_or_before(new, moment)
    if comparison_row is None:
        return None

    return RollEvent(
        outgoing=old.contract,
        incoming=new.contract,
        last_old=_to_datetime(old.chunk.timestamps[last_old_row]),
        first_new=_to_datetime(new.chunk.timestamps[first_new_row]),
        old_price=float(old.chunk.close[last_old_row]),
        new_price=float(new.chunk.close[comparison_row]),
        trigger=trigger,
        overlap_bars=int(shared.shape[0]),
        days_to_deadline=(
            old.contract.roll_deadline - _to_datetime(moment).astimezone(UTC).date()
        ).days,
    )


def _shared_bars(
    old: ContractQuotes, new: ContractQuotes
) -> tuple[NDArray[np.datetime64], NDArray[np.intp], NDArray[np.intp]]:
    """Return the instants both contracts quote, with each one's row positions.

    Args:
        old: The outgoing contract's series.
        new: The incoming contract's series.

    Returns:
        The shared instants and the index of each in the two chunks.

    Comparing on shared instants rather than on adjacent rows is what stops a
    contract whose vendor history starts late from being compared against the
    wrong days - which shifts every gap by however many bars the two feeds
    disagree about, and produces an adjustment that is confidently wrong.
    """
    shared, old_positions, new_positions = np.intersect1d(
        old.chunk.timestamps, new.chunk.timestamps, assume_unique=False, return_indices=True
    )
    return (shared, old_positions, new_positions)


def _deadline_index(
    shared: NDArray[np.datetime64],
    contract: FuturesContract,
    rule: RollRule,
    calendar: TradingCalendar | None,
) -> int:
    """Return the last shared-bar index at which a roll is still permitted.

    Args:
        shared: The shared instants.
        contract: The outgoing contract.
        rule: The roll policy.
        calendar: The trading calendar, or ``None`` for the contract's own.

    Returns:
        The index, or ``-1`` when every shared bar falls after the limit -
        meaning the two series overlap only past the point a roll was allowed,
        which is a data problem the caller must see rather than a roll.
    """
    limit = _latest_permitted(contract, rule, calendar)
    dates = shared.astype("datetime64[D]").astype("O")
    permitted = [index for index, day in enumerate(dates) if day <= limit]
    return permitted[-1] if permitted else -1


def _latest_permitted(
    contract: FuturesContract, rule: RollRule, calendar: TradingCalendar | None
) -> date:
    """Return the last date a roll out of a contract may happen.

    Args:
        contract: The outgoing contract.
        rule: The roll policy.
        calendar: The trading calendar, or ``None`` for the contract's own.

    Returns:
        The roll deadline less the rule's buffer, in trading days where a
        calendar is available and in calendar days where none is.
    """
    deadline = contract.roll_deadline
    if rule.buffer_days == 0:
        return deadline
    venue = _calendar_for(contract, rule, calendar)
    if venue is None:
        return deadline - timedelta(days=rule.buffer_days)
    current = deadline
    for _ in range(rule.buffer_days):
        current = venue.previous_trading_day(current)
    return current


def _calendar_for(
    contract: FuturesContract, rule: RollRule, calendar: TradingCalendar | None
) -> TradingCalendar | None:
    """Resolve which trading calendar governs a contract's roll arithmetic.

    Args:
        contract: The outgoing contract.
        rule: The roll policy, whose ``calendar`` field wins when set.
        calendar: An explicit calendar, which wins over both.

    Returns:
        The calendar, or ``None`` when no code is available anywhere - in which
        case the caller falls back to calendar days and says so.
    """
    if calendar is not None:
        return calendar
    code = rule.calendar or contract.calendar
    if not code:
        return None
    from aqrp.sessions.calendars import get_calendar  # noqa: PLC0415 - optional resolution

    return get_calendar(code)


def _resolved(old: ContractQuotes, new: ContractQuotes, rule: RollRule) -> RollTrigger:
    """Return the trigger an automatic rule actually used.

    Args:
        old: The outgoing contract's series.
        new: The incoming contract's series.
        rule: The roll policy.

    Returns:
        The requested trigger, unless it was
        :attr:`RollTrigger.AUTOMATIC` - in which case open interest where both
        contracts report it, volume where they do not, and the trading-day
        distance where neither column carries information.
    """
    if rule.trigger is not RollTrigger.AUTOMATIC:
        return rule.trigger
    if old.open_interest is not None and new.open_interest is not None:
        return RollTrigger.OPEN_INTEREST
    if bool(np.any(old.chunk.volume > 0)) and bool(np.any(new.chunk.volume > 0)):
        return RollTrigger.VOLUME
    return RollTrigger.TRADING_DAYS


def _trigger_index(
    old: ContractQuotes,
    new: ContractQuotes,
    old_rows: NDArray[np.intp],
    new_rows: NDArray[np.intp],
    rule: RollRule,
    deadline: int,
    calendar: TradingCalendar | None,
) -> int | None:
    """Return the first shared-bar index at which the rule's trigger fires.

    Args:
        old: The outgoing contract's series.
        new: The incoming contract's series.
        old_rows: Row of each shared instant in the outgoing chunk.
        new_rows: Row of each shared instant in the incoming chunk.
        rule: The roll policy.
        deadline: The last permitted index.
        calendar: The trading calendar, or ``None`` for the contract's own.

    Returns:
        The index, or ``None`` when the trigger does not fire in time.
    """
    trigger = _resolved(old, new, rule)
    if trigger.is_liquidity:
        return _liquidity_index(old, new, old_rows, new_rows, rule, deadline, trigger=trigger)
    return _date_index(old, new, new_rows, rule, deadline, trigger=trigger, calendar=calendar)


def _liquidity_index(
    old: ContractQuotes,
    new: ContractQuotes,
    old_rows: NDArray[np.intp],
    new_rows: NDArray[np.intp],
    rule: RollRule,
    deadline: int,
    *,
    trigger: RollTrigger,
) -> int | None:
    """Return the first index where the incoming contract leads on liquidity.

    Args:
        old: The outgoing contract's series.
        new: The incoming contract's series.
        old_rows: Row of each shared instant in the outgoing chunk.
        new_rows: Row of each shared instant in the incoming chunk.
        rule: The roll policy.
        deadline: The last permitted index.
        trigger: Which liquidity measure to read.

    Returns:
        The index at which the lead has held for ``confirmation_days``
        consecutive bars, or ``None``.

    The returned index is the *last* bar of the confirming run rather than its
    first. A rule confirmed over three bars has not been confirmed until the
    third, and rolling on the first would use information the rule did not yet
    have - which is look-ahead of exactly the kind the platform exists to make
    impossible.
    """
    if old_rows.shape[0] < _MINIMUM_OVERLAP:
        return None
    leads = np.ones(old_rows.shape[0], dtype=bool)
    if trigger.needs_volume:
        leads &= new.chunk.volume[new_rows] > old.chunk.volume[old_rows]
    if trigger.needs_open_interest:
        if old.open_interest is None or new.open_interest is None:
            return None
        leads &= new.open_interest[new_rows] > old.open_interest[old_rows]

    window = rule.confirmation_days
    if leads.shape[0] < window:
        return None
    # A run of `window` consecutive leads ending at index i+window-1 is the
    # `all` of the sliding window starting at i. The view is a stride trick, so
    # nothing is copied however long the history.
    confirmed = np.lib.stride_tricks.sliding_window_view(leads, window).all(axis=-1)
    candidates = np.flatnonzero(confirmed) + window - 1
    eligible = candidates[candidates <= deadline]
    return int(eligible[0]) if eligible.size else None


def _date_index(
    old: ContractQuotes,
    new: ContractQuotes,
    new_rows: NDArray[np.intp],
    rule: RollRule,
    deadline: int,
    *,
    trigger: RollTrigger,
    calendar: TradingCalendar | None,
) -> int | None:
    """Return the first index at or after a date trigger's threshold.

    Args:
        old: The outgoing contract's series.
        new: The incoming contract's series, used for its shared instants.
        new_rows: Row of each shared instant in the incoming chunk.
        rule: The roll policy.
        deadline: The last permitted index.
        trigger: Which date measure to read.
        calendar: The trading calendar, or ``None`` for the contract's own.

    Returns:
        The index, or ``None`` when no shared bar reaches the threshold.
    """
    if trigger is RollTrigger.FIRST_NOTICE:
        threshold = old.contract.roll_deadline
    elif trigger is RollTrigger.CALENDAR_DAYS:
        threshold = old.contract.roll_deadline - timedelta(days=rule.offset_days)
    else:
        threshold = _latest_permitted(
            old.contract,
            RollRule(
                trigger=RollTrigger.TRADING_DAYS,
                buffer_days=rule.offset_days,
                calendar=rule.calendar,
            ),
            calendar,
        )

    stamps = new.chunk.timestamps[new_rows].astype("datetime64[D]")
    position = int(np.searchsorted(stamps, np.datetime64(threshold, "D"), side="left"))
    return position if position <= deadline else None


def _first_after(quotes: ContractQuotes, moment: np.datetime64) -> int | None:
    """Return the row of the first bar strictly after an instant.

    Args:
        quotes: The contract's series.
        moment: The instant.

    Returns:
        The row, or ``None`` when the contract has no later bar - which is what
        happens when the rule points at the very last shared bar of a contract
        whose successor's history ends there too.
    """
    position = int(np.searchsorted(quotes.chunk.timestamps, moment, side="right"))
    return position if position < len(quotes.chunk) else None


def _last_at_or_before(quotes: ContractQuotes, moment: np.datetime64) -> int | None:
    """Return the row of the last bar at or before an instant.

    Args:
        quotes: The contract's series.
        moment: The instant.

    Returns:
        The row, or ``None`` when every bar is later - which happens when a
        back-month contract's history begins after the front pair's roll.
    """
    position = int(np.searchsorted(quotes.chunk.timestamps, moment, side="right")) - 1
    return position if position >= 0 else None


def _to_datetime(value: np.datetime64) -> datetime:
    """Convert a NumPy timestamp to an aware UTC datetime.

    Args:
        value: A ``datetime64`` scalar.

    Returns:
        The instant, in UTC.
    """
    nanoseconds = int(value.astype("datetime64[ns]").astype("int64"))
    return datetime.fromtimestamp(nanoseconds / 1e9, tz=UTC)
