"""An instrument's identity over time: what it was called, and when it stopped.

The question this module answers is the one that silently truncates most equity
research: *what was this called before?* A study of Meta that starts at the
ticker change finds nine years of history and misses eight. A study that starts
at the ISIN finds all seventeen. Neither is visibly wrong, and the difference is
the entire pre-2022 sample.

So identity is a **timeline**, not a field::

    timeline = IdentityTimeline.from_actions(schedule, "FB")
    timeline.current  # 'META'
    timeline.symbol_on(date(2019, 1, 1))  # 'FB'
    timeline.aliases()  # ('FB', 'META')
    timeline.is_live_on(date(2030, 1, 1))  # True, unless it was delisted

**A delisting is a fact, not an absence.** A series that simply stops is
indistinguishable from a series whose vendor stopped supplying it, and the two
call for opposite actions. :attr:`IdentityTimeline.terminated_on` says which,
and :meth:`IdentityTimeline.is_live_on` refuses to answer "yes" for a date after
a known ending.

**Survivorship is made visible rather than corrected.** The platform cannot
manufacture the prices of a company that was acquired in 2011 and whose data
nobody kept. What it can do is record that the instrument existed, that it
ended, and how - so that a universe built from live tickers can be *told* it is
biased instead of being quietly assumed unbiased. That is the whole
contribution: a study that knows its universe is survivor-biased can bound the
error; one that does not cannot.

**Chains are followed once and cycles are refused.** A → B → A is a data error,
and a resolver that looped on it would hang a pipeline rather than report a bad
record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.instruments.actions import ActionSchedule, CorporateActionType

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import date

    from aqrp.instruments.actions import CorporateAction

__all__ = [
    "IdentityTimeline",
    "SymbolPeriod",
    "Termination",
]


@dataclass(frozen=True, slots=True, order=True)
class SymbolPeriod:
    """The stretch of time an instrument traded under one name.

    Attributes:
        start: First date the name applied, or ``None`` for "from the
            beginning" - which is what the first period always carries, because
            no corporate action records when a listing began.
        end: First date it no longer applied, exclusive, or ``None`` for "still
            current". Half-open in the same direction as every other range in
            the platform.
        symbol: The name.
        reason: Why the name changed to this one, empty for the first period.

    Example:
        >>> from datetime import date
        >>> period = SymbolPeriod(start=None, end=date(2022, 6, 9), symbol="FB")
        >>> period.contains(date(2019, 1, 1))
        True
        >>> period.contains(date(2022, 6, 9))
        False
    """

    start: date | None
    end: date | None
    symbol: str
    reason: str = ""

    def __post_init__(self) -> None:
        """Validate the period.

        Raises:
            ValidationError: If the symbol is empty or the range is inverted.
        """
        if not self.symbol.strip():
            message = "a symbol period needs a symbol"
            raise ValidationError(message, context={"reason": self.reason})
        if self.start is not None and self.end is not None and self.end < self.start:
            message = "a symbol period ends before it begins"
            raise ValidationError(
                message,
                context={
                    "symbol": self.symbol,
                    "start": self.start.isoformat(),
                    "end": self.end.isoformat(),
                },
            )

    def contains(self, day: date) -> bool:
        """Return whether a date falls in the period.

        Args:
            day: The date.

        Returns:
            ``True`` when the date is at or after the start and before the end.
        """
        return (self.start is None or day >= self.start) and (self.end is None or day < self.end)

    def describe(self) -> dict[str, Any]:
        """Return the period as a JSON-ready mapping.

        Returns:
            Every field, with dates in ISO 8601.
        """
        return {
            "symbol": self.symbol,
            "start": None if self.start is None else self.start.isoformat(),
            "end": None if self.end is None else self.end.isoformat(),
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        start = "..." if self.start is None else self.start.isoformat()
        end = "..." if self.end is None else self.end.isoformat()
        return f"{start} to {end}: {self.symbol}"


@dataclass(frozen=True, slots=True)
class Termination:
    """How and when an instrument stopped existing.

    Attributes:
        day: The last date it existed on.
        kind: What ended it - a delisting or an acquisition.
        successor: The symbol holders received, for an acquisition settled in
            stock, or empty for one settled in cash and for every delisting.
        reason: The record's own note.

    Example:
        >>> from datetime import date
        >>> ending = Termination(day=date(2011, 5, 6), kind="acquisition", successor="BIGCO")
        >>> ending.has_successor
        True
    """

    day: date
    kind: str
    successor: str = ""
    reason: str = ""

    @property
    def has_successor(self) -> bool:
        """Return whether holders received another instrument."""
        return bool(self.successor.strip())

    def describe(self) -> dict[str, Any]:
        """Return the termination as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "day": self.day.isoformat(),
            "kind": self.kind,
            "successor": self.successor,
            "reason": self.reason,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        tail = f", holders received {self.successor}" if self.has_successor else ""
        return f"{self.day.isoformat()} {self.kind}{tail}"


@dataclass(frozen=True, slots=True)
class IdentityTimeline:
    """Every name one instrument has traded under, and how it ended.

    Attributes:
        periods: The name periods, ascending in time and contiguous.
        terminated: How the instrument ended, or ``None`` if it has not.

    Example:
        >>> from datetime import date
        >>> from aqrp.instruments.actions import ActionSchedule, CorporateAction
        >>> from aqrp.instruments.actions import CorporateActionType as Kind
        >>> schedule = ActionSchedule.of(
        ...     [CorporateAction(date(2022, 6, 9), Kind.TICKER_CHANGE, "FB", new_symbol="META")]
        ... )
        >>> timeline = IdentityTimeline.from_actions(schedule, "FB")
        >>> timeline.original, timeline.current
        ('FB', 'META')
        >>> timeline.symbol_on(date(2019, 1, 1))
        'FB'
        >>> timeline.symbol_on(date(2023, 1, 1))
        'META'
        >>> timeline.aliases()
        ('FB', 'META')
        >>> timeline.is_live_on(date(2030, 1, 1))
        True
    """

    periods: tuple[SymbolPeriod, ...]
    terminated: Termination | None = None

    def __post_init__(self) -> None:
        """Validate the timeline.

        Raises:
            ValidationError: If it holds no period, if the periods are not
                contiguous, or if a symbol repeats. A repeated symbol means the
                chain has a cycle, and a resolver following it would not stop.
        """
        if not self.periods:
            message = "an identity timeline needs at least one symbol period"
            raise ValidationError(message, context={})
        names = [period.symbol.upper() for period in self.periods]
        if len(set(names)) != len(names):
            message = "the identity chain revisits a symbol"
            raise ValidationError(message, context={"chain": names})
        for earlier, later in zip(self.periods, self.periods[1:], strict=False):
            if earlier.end is None or earlier.end != later.start:
                message = "symbol periods must be contiguous"
                raise ValidationError(
                    message,
                    context={"left": str(earlier), "right": str(later)},
                )

    def __len__(self) -> int:
        """Return how many names the instrument has had."""
        return len(self.periods)

    def __iter__(self) -> Iterator[SymbolPeriod]:
        """Iterate the name periods in time order."""
        return iter(self.periods)

    @property
    def original(self) -> str:
        """Return the earliest name."""
        return self.periods[0].symbol

    @property
    def current(self) -> str:
        """Return the latest name."""
        return self.periods[-1].symbol

    @property
    def terminated_on(self) -> date | None:
        """Return the date the instrument stopped existing, or ``None``."""
        return None if self.terminated is None else self.terminated.day

    def aliases(self) -> tuple[str, ...]:
        """Return every name the instrument has traded under, sorted.

        Returns:
            The names, uppercased. What a data loader searches a vendor
            directory with, so that a file named after any of them is found.
        """
        return tuple(sorted({period.symbol.upper() for period in self.periods}))

    def symbol_on(self, day: date) -> str:
        """Return the name the instrument traded under on a date.

        Args:
            day: The date.

        Returns:
            The name. A timeline built from corporate actions knows when names
            *changed* and never when the listing began or ended, so the first
            period is open at its start and the last is open at its end: every
            date has an answer, and a date before the first change gets the
            earliest name rather than an error.
        """
        return self.period_on(day).symbol

    def period_on(self, day: date) -> SymbolPeriod:
        """Return the name period covering a date.

        Args:
            day: The date.

        Returns:
            The period. The periods are contiguous and open at both ends of the
            timeline, so exactly one covers any date.
        """
        index = 0
        for position, period in enumerate(self.periods):
            if period.start is not None and day >= period.start:
                index = position
        return self.periods[index]

    def is_live_on(self, day: date) -> bool:
        """Return whether the instrument still existed on a date.

        Args:
            day: The date.

        Returns:
            ``False`` only when a termination is known and the date is after it.
            Absence of a termination record is not evidence of survival, and the
            docstring says so where a caller will read it: this answers "is it
            known to have ended", not "is it certainly still trading".
        """
        return self.terminated is None or day <= self.terminated.day

    @classmethod
    def from_actions(cls, schedule: ActionSchedule, symbol: str) -> IdentityTimeline:
        """Build a timeline by following an instrument's identity chain.

        Args:
            schedule: Every known action, for every symbol.
            symbol: The name to start from - any name in the chain, not
                necessarily the earliest.

        Returns:
            The timeline, from the earliest name the schedule reaches back to
            through to the latest, with the termination if one is recorded.

        Raises:
            DataIntegrityError: If the chain has a cycle. Refused with the chain
                named rather than followed, because a resolver that looped would
                hang a pipeline instead of reporting a bad vendor record.

        Example:
            >>> from datetime import date
            >>> from aqrp.instruments.actions import ActionSchedule, CorporateAction
            >>> from aqrp.instruments.actions import CorporateActionType as Kind
            >>> schedule = ActionSchedule.of(
            ...     [
            ...         CorporateAction(date(2015, 1, 5), Kind.TICKER_CHANGE, "A", new_symbol="B"),
            ...         CorporateAction(date(2020, 3, 2), Kind.MERGER, "B", new_symbol="C"),
            ...         CorporateAction(date(2024, 7, 1), Kind.DELISTING, "C"),
            ...     ]
            ... )
            >>> timeline = IdentityTimeline.from_actions(schedule, "B")
            >>> [period.symbol for period in timeline]
            ['A', 'B', 'C']
            >>> timeline.is_live_on(date(2025, 1, 1))
            False
        """
        start = _walk_back(schedule, symbol.strip().upper())
        changes = _walk_forward(schedule, start)

        periods: list[SymbolPeriod] = []
        name = start
        previous: date | None = None
        reason = ""
        for action in changes:
            periods.append(
                SymbolPeriod(start=previous, end=action.ex_date, symbol=name, reason=reason)
            )
            name = action.new_symbol.strip().upper()
            previous = action.ex_date
            reason = action.kind.value
        periods.append(SymbolPeriod(start=previous, end=None, symbol=name, reason=reason))

        return cls(periods=tuple(periods), terminated=_termination(schedule, name))

    def describe(self) -> dict[str, Any]:
        """Return the timeline as a JSON-ready mapping.

        Returns:
            Every period, the aliases and the termination.
        """
        return {
            "original": self.original,
            "current": self.current,
            "aliases": list(self.aliases()),
            "periods": [period.describe() for period in self.periods],
            "terminated": None if self.terminated is None else self.terminated.describe(),
        }

    def lines(self) -> list[str]:
        """Return the timeline as human-readable lines.

        Returns:
            One line per period, then the termination if there is one.
        """
        lines = [str(period) for period in self.periods]
        if self.terminated is not None:
            lines.append(str(self.terminated))
        return lines


def _walk_back(schedule: ActionSchedule, symbol: str) -> str:
    """Return the earliest name in an instrument's chain.

    Args:
        schedule: Every known action.
        symbol: Any name in the chain.

    Returns:
        The earliest name the schedule reaches back to.

    Raises:
        DataIntegrityError: If the chain has a cycle.
    """
    predecessors = {
        action.new_symbol.strip().upper(): action.symbol.strip().upper()
        for action in schedule
        if action.kind.changes_identity and action.new_symbol
    }
    seen = {symbol}
    current = symbol
    while current in predecessors:
        current = predecessors[current]
        if current in seen:
            message = "the identity chain forms a cycle"
            raise DataIntegrityError(message, context={"chain": sorted(seen), "at": current})
        seen.add(current)
    return current


def _walk_forward(schedule: ActionSchedule, symbol: str) -> tuple[CorporateAction, ...]:
    """Return the identity changes from a name forward, in order.

    Args:
        schedule: Every known action.
        symbol: The earliest name.

    Returns:
        The chain of identity-changing actions.

    Raises:
        DataIntegrityError: If the chain has a cycle.
    """
    successors: dict[str, CorporateAction] = {}
    for action in schedule:
        if action.kind.changes_identity and action.new_symbol:
            successors.setdefault(action.symbol.strip().upper(), action)

    chain: list[CorporateAction] = []
    seen = {symbol}
    current = symbol
    while current in successors:
        action = successors[current]
        chain.append(action)
        current = action.new_symbol.strip().upper()
        if current in seen:
            message = "the identity chain forms a cycle"
            raise DataIntegrityError(message, context={"chain": sorted(seen), "at": current})
        seen.add(current)
    return tuple(chain)


def _termination(schedule: ActionSchedule, symbol: str) -> Termination | None:
    """Return how an instrument ended, if the schedule records it.

    Args:
        schedule: Every known action.
        symbol: The final name in the chain.

    Returns:
        The termination, or ``None`` when nothing records an ending. The
        *earliest* ending wins when a vendor records more than one: a delisting
        followed by a later acquisition record is a data artefact, and the first
        date is the conservative reading of when prices stopped being real.
    """
    wanted = symbol.strip().upper()
    endings = [
        action
        for action in schedule
        if action.kind.ends_series and action.symbol.strip().upper() == wanted
    ]
    if not endings:
        return None
    first = min(endings, key=lambda action: action.ex_date)
    successor = first.new_symbol if first.kind is CorporateActionType.ACQUISITION else ""
    return Termination(
        day=first.ex_date,
        kind=first.kind.value,
        successor=successor,
        reason=first.notes,
    )
