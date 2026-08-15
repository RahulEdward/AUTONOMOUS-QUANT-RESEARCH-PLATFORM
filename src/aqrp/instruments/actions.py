"""Corporate actions: the twelve events that make an equity history discontinuous.

An equity price series is not a record of one thing. Over twenty years the
shares change in number, the entitlement to a dividend detaches and reattaches
four times a year, the ticker changes, the company merges, and none of it is
market movement. Every one of those events puts a step in the printed series
that a return calculation reads as a return.

The twelve kinds here divide cleanly into three groups, and the division is the
reason the module is shaped as it is:

**Five change the price.** Cash and special dividends, splits, reverse splits
and bonus issues are corrected by :mod:`aqrp.instruments.equities` into ordinary
:class:`~aqrp.instruments.adjustment.AdjustmentFactor` values. A rights issue and
a spin-off make seven - both are distributions of value, and both are handled by
the same arithmetic once their value per share is known.

**Three change the identity.** A ticker change, a symbol change and a merger
mean the series continues under another name.
:mod:`aqrp.instruments.identity` resolves those into a timeline, so that a study
of Meta over fifteen years finds Facebook's history rather than an empty result.

**Two end it.** A delisting and an acquisition mean there is no later price. A
platform that quietly carried the last print forward would produce a flat tail
that every volatility estimator would read as an extraordinarily calm period.

**An action is identified by its content.** :attr:`CorporateAction.action_id` is
a digest of the fields that matter, so the same split arriving from two vendors
is one action, and applying it twice is prevented by
:class:`~aqrp.instruments.adjustment.AdjustedSeries` rather than by hoping the
loader deduplicated.

**The ex-date is the one that matters.** A dividend has a declaration date, an
ex-date, a record date and a pay date, and only the ex-date changes the price -
it is the first date the share trades without the entitlement. Storing the other
three is useful; adjusting on any of them is a one-to-three-day error in the
correction, applied to every bar before it.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import NotFoundError, ValidationError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

__all__ = [
    "ActionSchedule",
    "CorporateAction",
    "CorporateActionType",
]

#: The instant of day an action takes effect. Market open in the venue's own
#: clock would be more precise and is not knowable from an action record, which
#: carries dates rather than times. UTC midnight is chosen because it is the
#: only instant that puts the correction strictly before the ex-date's first bar
#: for every venue on earth: a factor effective at midnight adjusts yesterday's
#: bars and not today's, which is exactly the definition of an ex-date.
_EFFECTIVE_TIME: Final[time] = time(0, 0)


class CorporateActionType(enum.StrEnum):
    """What kind of event interrupted an equity's price history."""

    CASH_DIVIDEND = "cash_dividend"
    """An ordinary, recurring cash distribution. The price falls by roughly the
    dividend on the ex-date, and a total-return series adds it back."""

    SPECIAL_DIVIDEND = "special_dividend"
    """A one-off cash distribution, often large enough to be a material share of
    the price. Separated from the ordinary kind because a dividend-yield study
    that includes specials measures something different from one that does
    not - and because an exchange sometimes adjusts option strikes for a special
    and not for an ordinary."""

    STOCK_SPLIT = "stock_split"
    """More shares, proportionally lower price. Two-for-one halves the price and
    doubles the volume."""

    REVERSE_SPLIT = "reverse_split"
    """Fewer shares, proportionally higher price. Usually a listing-compliance
    action, which is itself information: a series with two reverse splits in it
    is not a series to test a mean-reversion rule on."""

    BONUS_ISSUE = "bonus_issue"
    """Additional shares issued free to holders. Arithmetically a split; kept
    separate because the accounting and the tax treatment differ, and because
    a study of issuance behaviour needs to tell them apart."""

    RIGHTS_ISSUE = "rights_issue"
    """The right to buy new shares below the market price. The price falls to
    the theoretical ex-rights price, which is a weighted average of the old
    price and the subscription price - so unlike a split the correction depends
    on the price at the time."""

    SPINOFF = "spinoff"
    """Part of the company distributed as shares in another. The parent's price
    falls by the value distributed, exactly like a special dividend paid in
    stock."""

    TICKER_CHANGE = "ticker_change"
    """The venue's trading ticker changed while the listing did not. The series
    continues; only its name does not."""

    SYMBOL_CHANGE = "symbol_change"
    """The identifier the *platform* knows the instrument by changed - a venue
    migration, a vendor re-identification, a share-class relabelling. Kept
    distinct from a ticker change because the two resolve against different
    records: a ticker change is a fact about the market, and a symbol change is
    a fact about the data."""

    SPINOFF_PARENT = "spinoff_parent"
    """The counterpart record on the *new* entity created by a spin-off, whose
    history begins on that date and has no earlier prices. Distinguished from a
    plain listing because the parent is named, which is what lets a study
    reconstruct the combined entity."""

    MERGER = "merger"
    """The company combined with another and the series continues under the
    survivor's identity, usually at an exchange ratio."""

    ACQUISITION = "acquisition"
    """The company was bought, holders were paid, and there is no later price.
    An ending, not a continuation - which is why it is not a merger."""

    DELISTING = "delisting"
    """The listing ended. There is no later price and there is no successor."""

    @property
    def adjusts_price(self) -> bool:
        """Return whether the event puts a step in the printed price."""
        return self in _PRICE_AFFECTING

    @property
    def adjusts_volume(self) -> bool:
        """Return whether the event changes the share count and so the volume."""
        return self in _SHARE_COUNT_AFFECTING

    @property
    def is_distribution(self) -> bool:
        """Return whether value left the company."""
        return self in {
            CorporateActionType.CASH_DIVIDEND,
            CorporateActionType.SPECIAL_DIVIDEND,
            CorporateActionType.SPINOFF,
        }

    @property
    def changes_identity(self) -> bool:
        """Return whether the series continues under a different name."""
        return self in {
            CorporateActionType.TICKER_CHANGE,
            CorporateActionType.SYMBOL_CHANGE,
            CorporateActionType.MERGER,
        }

    @property
    def ends_series(self) -> bool:
        """Return whether there is no price after the event."""
        return self in {CorporateActionType.DELISTING, CorporateActionType.ACQUISITION}


#: The kinds that change the price. Held as a module constant rather than
#: recomputed inside the property: the property is consulted once per action per
#: pass, and a set literal rebuilt each time is the kind of cost that only shows
#: up on the twenty-thousand-action schedule nobody tested against.
_PRICE_AFFECTING: Final[frozenset[CorporateActionType]] = frozenset(
    {
        CorporateActionType.CASH_DIVIDEND,
        CorporateActionType.SPECIAL_DIVIDEND,
        CorporateActionType.STOCK_SPLIT,
        CorporateActionType.REVERSE_SPLIT,
        CorporateActionType.BONUS_ISSUE,
        CorporateActionType.RIGHTS_ISSUE,
        CorporateActionType.SPINOFF,
    }
)

#: The kinds that change how many shares exist, and therefore how a volume
#: printed before the event compares with one printed after.
_SHARE_COUNT_AFFECTING: Final[frozenset[CorporateActionType]] = frozenset(
    {
        CorporateActionType.STOCK_SPLIT,
        CorporateActionType.REVERSE_SPLIT,
        CorporateActionType.BONUS_ISSUE,
        CorporateActionType.RIGHTS_ISSUE,
    }
)


@dataclass(frozen=True, slots=True, order=True)
class CorporateAction:
    """One event in an instrument's life.

    Ordered by ex-date first, then by kind and symbol, so that a schedule sorts
    deterministically and two schedules built from the same vendor file in
    different orders fingerprint identically.

    Attributes:
        ex_date: The first date the instrument trades without the entitlement.
            The only date that changes a price, and therefore the only one this
            module adjusts on.
        kind: What happened.
        symbol: The instrument the action applies to, as known before it.
        cash_amount: Cash per share, for the dividend kinds and as the value per
            share for a spin-off.
        terms_new: New shares received, for the share-count kinds. A two-for-one
            split is ``terms_new=2, terms_old=1``; a one-for-ten reverse split is
            ``terms_new=1, terms_old=10``; a one-for-five bonus issue is
            ``terms_new=6, terms_old=5``, because the holder ends with six shares
            for every five held.
        terms_old: Shares previously held, for the share-count kinds.
        subscription_price: The price new shares may be bought at, for a rights
            issue.
        reference_price: The price the action's value is measured against, where
            the correction needs one - a rights issue's theoretical ex-rights
            price, or a spin-off quoted as a fraction. Zero means "use the last
            close before the ex-date", which is what a vendor record normally
            implies.
        new_symbol: What the instrument is called afterwards, for the identity
            kinds.
        currency: The currency ``cash_amount`` and ``subscription_price`` are
            quoted in.
        exchange: The venue, for the record.
        record_date: When the register is fixed. Stored, never adjusted on.
        pay_date: When the cash arrives. Stored, never adjusted on.
        source: Where the record came from - a vendor, a filing, a file name.
        notes: Anything a reader would want and the fields do not carry.

    Example:
        >>> from datetime import date
        >>> split = CorporateAction(
        ...     ex_date=date(2026, 6, 1),
        ...     kind=CorporateActionType.STOCK_SPLIT,
        ...     symbol="ACME",
        ...     terms_new=2.0,
        ...     terms_old=1.0,
        ... )
        >>> split.share_ratio
        2.0
        >>> split.kind.adjusts_volume
        True
        >>> len(split.action_id) > 0
        True
        >>> dividend = CorporateAction(
        ...     ex_date=date(2026, 3, 5),
        ...     kind=CorporateActionType.CASH_DIVIDEND,
        ...     symbol="ACME",
        ...     cash_amount=0.42,
        ... )
        >>> dividend.share_ratio
        1.0
    """

    ex_date: date
    kind: CorporateActionType
    symbol: str
    cash_amount: float = 0.0
    terms_new: float = 1.0
    terms_old: float = 1.0
    subscription_price: float = 0.0
    reference_price: float = 0.0
    new_symbol: str = ""
    currency: str = "USD"
    exchange: str = ""
    record_date: date | None = None
    pay_date: date | None = None
    source: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        """Validate the action against the requirements of its kind.

        Raises:
            ValidationError: If the symbol is empty, if a required quantity is
                missing or non-positive for the kind, if a split's terms move
                the wrong way, or if an identity change names no successor.

        Each check exists because the failure it prevents is silent. A split
        recorded with ``terms_new=1, terms_old=1`` adjusts nothing and leaves the
        step in the series; a reverse split recorded as a split multiplies the
        history in the wrong direction; a merger with no successor makes a
        timeline that ends where the data does not.
        """
        if not self.symbol.strip():
            message = "a corporate action needs a symbol"
            raise ValidationError(message, context={"kind": self.kind.value})
        _validate_terms(self)
        _validate_amounts(self)
        if self.kind.changes_identity and not self.new_symbol.strip():
            message = "an identity-changing action must name the successor symbol"
            raise ValidationError(
                message,
                context={"kind": self.kind.value, "symbol": self.symbol},
            )
        for name, value in (("record_date", self.record_date), ("pay_date", self.pay_date)):
            if value is not None and value < self.ex_date:
                message = "a record or pay date cannot precede the ex-date"
                raise ValidationError(
                    message,
                    context={"symbol": self.symbol, name: value.isoformat()},
                )

    @property
    def share_ratio(self) -> float:
        """Return how many shares a holder ends with per share held.

        Returns:
            ``terms_new / terms_old`` for the share-count kinds, and ``1.0`` for
            every other kind - so a caller composing ratios across a mixed
            schedule never has to branch.
        """
        if not self.kind.adjusts_volume:
            return 1.0
        return self.terms_new / self.terms_old

    @property
    def effective(self) -> datetime:
        """Return the instant the correction takes effect.

        Returns:
            UTC midnight on the ex-date. Every bar strictly before it is
            corrected, which puts the last pre-ex-date bar on the old basis and
            the ex-date's own bars on the new one.
        """
        return datetime.combine(self.ex_date, _EFFECTIVE_TIME, tzinfo=UTC)

    @property
    def action_id(self) -> str:
        """Return a content digest identifying the action.

        Returns:
            A hex digest over the fields that determine what the action *does*.
            Provenance fields - ``source`` and ``notes`` - are excluded, so the
            same split reported by two vendors is one action rather than two,
            and the duplicate guard works across feeds.
        """
        return hash_value(
            {
                "ex_date": self.ex_date.isoformat(),
                "kind": self.kind.value,
                "symbol": self.symbol.upper(),
                "cash_amount": self.cash_amount,
                "terms_new": self.terms_new,
                "terms_old": self.terms_old,
                "subscription_price": self.subscription_price,
                "reference_price": self.reference_price,
                "new_symbol": self.new_symbol.upper(),
                "currency": self.currency,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the action as a JSON-ready mapping.

        Returns:
            Every field, plus the derived identifier and share ratio.
        """
        return {
            "action_id": self.action_id,
            "ex_date": self.ex_date.isoformat(),
            "kind": self.kind.value,
            "symbol": self.symbol,
            "cash_amount": self.cash_amount,
            "terms_new": self.terms_new,
            "terms_old": self.terms_old,
            "share_ratio": self.share_ratio,
            "subscription_price": self.subscription_price,
            "reference_price": self.reference_price,
            "new_symbol": self.new_symbol,
            "currency": self.currency,
            "exchange": self.exchange,
            "record_date": None if self.record_date is None else self.record_date.isoformat(),
            "pay_date": None if self.pay_date is None else self.pay_date.isoformat(),
            "source": self.source,
            "notes": self.notes,
        }

    def description(self) -> str:
        """Return the action without its date.

        Returns:
            A phrase such as ACME stock_split 2-for-1. Used as an adjustment
            factor's reason, where the date is already the record's own
            first column and repeating it reads as a bug.
        """
        return f"{self.symbol} {self.kind.value}{_detail_phrase(self)}"

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.ex_date.isoformat()} {self.description()}"


def _validate_terms(action: CorporateAction) -> None:
    """Check the share-count terms of an action.

    Args:
        action: The action.

    Raises:
        ValidationError: If a share-count kind has non-positive terms, or if a
            split and a reverse split are recorded in each other's direction.
    """
    if not action.kind.adjusts_volume:
        return
    for name, value in (("terms_new", action.terms_new), ("terms_old", action.terms_old)):
        if value <= 0:
            message = "share terms must be strictly positive"
            raise ValidationError(
                message, context={"symbol": action.symbol, "kind": action.kind.value, name: value}
            )
    ratio = action.terms_new / action.terms_old
    if action.kind is CorporateActionType.STOCK_SPLIT and ratio <= 1.0:
        message = "a stock split must increase the share count"
        raise ValidationError(message, context={"symbol": action.symbol, "ratio": ratio})
    if action.kind is CorporateActionType.REVERSE_SPLIT and ratio >= 1.0:
        message = "a reverse split must decrease the share count"
        raise ValidationError(message, context={"symbol": action.symbol, "ratio": ratio})
    if action.kind is CorporateActionType.BONUS_ISSUE and ratio <= 1.0:
        message = "a bonus issue must increase the share count"
        raise ValidationError(message, context={"symbol": action.symbol, "ratio": ratio})


def _validate_amounts(action: CorporateAction) -> None:
    """Check the cash quantities of an action.

    Args:
        action: The action.

    Raises:
        ValidationError: If a dividend or spin-off carries no value, or a rights
            issue no subscription price.
    """
    needs_cash = {
        CorporateActionType.CASH_DIVIDEND,
        CorporateActionType.SPECIAL_DIVIDEND,
        CorporateActionType.SPINOFF,
    }
    if action.kind in needs_cash and action.cash_amount <= 0:
        message = "a distribution must carry a positive value per share"
        raise ValidationError(
            message,
            context={
                "symbol": action.symbol,
                "kind": action.kind.value,
                "cash_amount": action.cash_amount,
            },
        )
    if action.kind is CorporateActionType.RIGHTS_ISSUE and action.subscription_price <= 0:
        message = "a rights issue must carry a positive subscription price"
        raise ValidationError(
            message,
            context={"symbol": action.symbol, "subscription_price": action.subscription_price},
        )
    for name, value in (
        ("cash_amount", action.cash_amount),
        ("subscription_price", action.subscription_price),
        ("reference_price", action.reference_price),
    ):
        if value < 0:
            message = "a corporate action amount must not be negative"
            raise ValidationError(message, context={"symbol": action.symbol, name: value})


def _detail_phrase(action: CorporateAction) -> str:
    """Return the kind-specific part of an action's human rendering.

    Args:
        action: The action.

    Returns:
        A phrase, empty for a kind with no distinguishing quantity.
    """
    if action.kind.adjusts_volume:
        return f" {action.terms_new:g}-for-{action.terms_old:g}"
    if action.kind.is_distribution:
        return f" {action.cash_amount:g} {action.currency}"
    if action.kind.changes_identity:
        return f" -> {action.new_symbol}"
    return ""


@dataclass(frozen=True, slots=True)
class ActionSchedule:
    """Every action known for one or more instruments, sorted and deduplicated.

    Attributes:
        actions: The actions, ascending by ex-date.

    Example:
        >>> from datetime import date
        >>> schedule = ActionSchedule.of(
        ...     [
        ...         CorporateAction(
        ...             date(2026, 6, 1), CorporateActionType.STOCK_SPLIT, "ACME", terms_new=2.0
        ...         ),
        ...         CorporateAction(
        ...             date(2026, 3, 5),
        ...             CorporateActionType.CASH_DIVIDEND,
        ...             "ACME",
        ...             cash_amount=0.42,
        ...         ),
        ...     ]
        ... )
        >>> [action.kind.value for action in schedule]
        ['cash_dividend', 'stock_split']
        >>> len(schedule.price_affecting())
        2
        >>> schedule.symbols()
        ('ACME',)
    """

    actions: tuple[CorporateAction, ...] = ()

    def __post_init__(self) -> None:
        """Validate the schedule.

        Raises:
            ValidationError: If the actions are not sorted, or if two actions
                share an identifier. Both are refused rather than repaired: a
                schedule is a record of what a vendor said, and silently
                dropping half of a contradiction is how a missing split becomes
                a permanent 50% error in a backtest.
        """
        if list(self.actions) != sorted(self.actions):
            message = "actions must be sorted; build the schedule with ActionSchedule.of"
            raise ValidationError(message, context={"count": len(self.actions)})
        identifiers = [action.action_id for action in self.actions]
        if len(set(identifiers)) != len(identifiers):
            duplicated = sorted({key for key in identifiers if identifiers.count(key) > 1})
            message = "the schedule holds duplicate actions"
            raise ValidationError(message, context={"action_ids": duplicated[:5]})

    @classmethod
    def of(cls, actions: Iterable[CorporateAction]) -> ActionSchedule:
        """Build a schedule, sorting and dropping exact duplicates.

        Args:
            actions: The actions, in any order.

        Returns:
            The schedule.

        Duplicates are dropped here rather than refused because the same split
        arriving from two vendor files is the normal case, and
        :attr:`CorporateAction.action_id` is precisely the test of whether they
        are the same event. Two records that *disagree* have different digests
        and both survive, where the constructor's duplicate check cannot see
        them - which is the right place for the argument to happen.
        """
        seen: dict[str, CorporateAction] = {}
        for action in actions:
            seen.setdefault(action.action_id, action)
        return cls(actions=tuple(sorted(seen.values())))

    def __len__(self) -> int:
        """Return how many actions the schedule holds."""
        return len(self.actions)

    def __bool__(self) -> bool:
        """Return whether the schedule holds any action."""
        return bool(self.actions)

    def __iter__(self) -> Iterator[CorporateAction]:
        """Iterate the actions in ex-date order."""
        return iter(self.actions)

    def symbols(self) -> tuple[str, ...]:
        """Return every symbol the schedule mentions, sorted.

        Returns:
            Both the symbols acted on and the successors named.
        """
        names = {action.symbol.upper() for action in self.actions}
        names |= {action.new_symbol.upper() for action in self.actions if action.new_symbol}
        return tuple(sorted(names))

    def for_symbol(self, symbol: str) -> ActionSchedule:
        """Return the actions applying to one symbol.

        Args:
            symbol: The symbol, case-insensitive.

        Returns:
            A schedule holding only that symbol's actions. Successors are *not*
            followed: resolving a chain of identities is
            :mod:`aqrp.instruments.identity`'s job, and doing it silently here
            would make "the actions for ACME" mean different things depending on
            what else the schedule happened to contain.
        """
        wanted = symbol.strip().upper()
        return ActionSchedule(
            actions=tuple(action for action in self.actions if action.symbol.upper() == wanted)
        )

    def between(self, start: date | None = None, end: date | None = None) -> ActionSchedule:
        """Return the actions in a half-open date range.

        Args:
            start: Inclusive lower bound, or ``None``.
            end: Exclusive upper bound, or ``None``.

        Returns:
            The narrowed schedule. Half-open in the same direction as every
            other range in the platform.
        """
        return ActionSchedule(
            actions=tuple(
                action
                for action in self.actions
                if (start is None or action.ex_date >= start)
                and (end is None or action.ex_date < end)
            )
        )

    def of_kind(self, *kinds: CorporateActionType) -> ActionSchedule:
        """Return the actions of the given kinds.

        Args:
            *kinds: The kinds to keep.

        Returns:
            The narrowed schedule.
        """
        wanted = set(kinds)
        return ActionSchedule(
            actions=tuple(action for action in self.actions if action.kind in wanted)
        )

    def price_affecting(self) -> ActionSchedule:
        """Return the actions that put a step in the printed price."""
        return ActionSchedule(
            actions=tuple(action for action in self.actions if action.kind.adjusts_price)
        )

    def identity_affecting(self) -> ActionSchedule:
        """Return the actions that change or end the instrument's identity."""
        return ActionSchedule(
            actions=tuple(
                action
                for action in self.actions
                if action.kind.changes_identity or action.kind.ends_series
            )
        )

    def get(self, action_id: str) -> CorporateAction:
        """Return one action by identifier.

        Args:
            action_id: The content digest.

        Returns:
            The action.

        Raises:
            NotFoundError: If the schedule does not hold it.
        """
        for action in self.actions:
            if action.action_id == action_id:
                return action
        message = "the schedule holds no such action"
        raise NotFoundError(message, context={"action_id": action_id, "count": len(self.actions)})

    def merge(self, other: ActionSchedule) -> ActionSchedule:
        """Return the union of two schedules.

        Args:
            other: The schedule to merge in.

        Returns:
            One schedule, re-sorted and deduplicated by identifier.
        """
        return ActionSchedule.of([*self.actions, *other.actions])

    def fingerprint(self) -> str:
        """Return a content digest of the whole schedule.

        Returns:
            A hex digest over every action's identifier, in order. What a
            reproducible pipeline records so that a rerun can prove it saw the
            same corporate-action data.
        """
        return hash_value([action.action_id for action in self.actions])

    def describe(self) -> dict[str, Any]:
        """Return the schedule as a JSON-ready mapping.

        Returns:
            The fingerprint, the counts by kind, the span and every action.
        """
        counts: dict[str, int] = {}
        for action in self.actions:
            counts[action.kind.value] = counts.get(action.kind.value, 0) + 1
        return {
            "fingerprint": self.fingerprint(),
            "count": len(self.actions),
            "symbols": list(self.symbols()),
            "kinds": dict(sorted(counts.items())),
            "first_ex_date": self.actions[0].ex_date.isoformat() if self.actions else None,
            "last_ex_date": self.actions[-1].ex_date.isoformat() if self.actions else None,
            "detail": [action.describe() for action in self.actions],
        }

    def lines(self) -> list[str]:
        """Return the schedule as human-readable lines.

        Returns:
            One line per action, or a single line saying there are none.
        """
        if not self.actions:
            return ["no corporate actions"]
        return [str(action) for action in self.actions]
