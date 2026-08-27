"""Account state: five readings that are not interchangeable, and a snapshot.

MetaTrader reports balance, equity, margin, free margin and margin level as five
floats on one structure. This module makes them five *types*, and the reason is
guarantee 9 - *missing or invalid data is represented explicitly* - meeting the
one number in the set that lies.

**Margin level is the reason.** MetaTrader reports ``margin_level`` as ``0.0``
when no margin is in use. That is not a margin level of zero. A margin level of
zero would mean equity of nothing against margin in use, which is a margin call
in progress; no margin in use means the account is flat and the ratio is
undefined. The two are opposite conditions and the terminal renders both as
``0.0``. So :class:`MarginLevel` carries a
:class:`~aqrp.mt5.enums.ValueStatus`, ``UNDEFINED`` is one of its members, and
:meth:`MarginLevel.undefined` is how a flat account is recorded.

The same discipline applies to the other four, for the reason Module 029 gives
about a dashboard: a balance that could not be read and renders as ``0.00`` does
not merely lose information, it reassures. There is no ``or 0`` anywhere in this
module.

**Why five types rather than one with a label.** Because they are not
interchangeable and the type system can say so. Equity minus margin is free
margin; balance minus equity is unrealised profit; margin level is a percentage
and not money at all. Passing one where another is expected is a bug that a
single ``AccountValue`` with a ``kind`` field would carry silently to production,
and this platform has spent twenty-nine modules preferring the error at
construction.

**Nothing here computes.** :class:`AccountSnapshot` does not derive free margin
from equity and margin even though the arithmetic is trivial, because the broker
is the authority on its own margin arithmetic and brokers differ - hedged
accounts, netting accounts, and per-symbol margin rates all change the answer. A
derived free margin that disagreed with the terminal's would be wrong in exactly
the situation where it mattered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, Self, runtime_checkable

from aqrp.mt5.enums import ValueStatus
from aqrp.mt5.errors import MT5SpecError
from aqrp.mt5.guard import check_value_is_not_invented
from aqrp.mt5.identity import snapshot_identity
from aqrp.mt5.serialization import (
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    sorted_mapping,
    stamp,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = [
    "AccountSnapshot",
    "AccountValue",
    "Balance",
    "Equity",
    "FreeMargin",
    "MT5Account",
    "Margin",
    "MarginLevel",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountValue:
    """One money reading from an account, or one explained absence.

    The base of :class:`Balance`, :class:`Equity`, :class:`Margin` and
    :class:`FreeMargin`. Not used directly: the four subclasses exist so that the
    type system distinguishes readings the arithmetic does not.

    Attributes:
        amount: The number. ``None`` when there is none, always.
        currency: The account's deposit currency, as the broker names it.
        status: Whether it was read, and if not, why not.
        reason: Why there is no number. **Required** for every absence.

    Raises:
        MT5DataError: If the number and the status disagree, or an absence states
            no reason.

    Example:
        >>> Balance(amount=10_000.0, currency="USD").amount
        10000.0
        >>> Equity.unavailable("the terminal returned no account record").amount is None
        True
    """

    #: What this reading is called, in errors and in serialised form. Overridden
    #: by each subclass, so a stored document names the reading rather than the
    #: base class.
    KIND: ClassVar[str] = "account_value"

    amount: float | None = None
    currency: str = ""
    status: ValueStatus = ValueStatus.OBSERVED
    reason: str = ""

    def __post_init__(self) -> None:
        """Refuse a reading that disagrees with its own status.

        Raises:
            MT5DataError: If an absent reading carries a number, an observed one
                carries none, or an absence states no reason.
        """
        object.__setattr__(self, "currency", self.currency.strip())
        object.__setattr__(self, "reason", self.reason.strip())
        check_value_is_not_invented(
            status=self.status, amount=self.amount, reason=self.reason, name=self.KIND
        )

    @property
    def is_observed(self) -> bool:
        """Return whether a number was actually read.

        Returns:
            ``True`` only when the broker supplied one.
        """
        return self.status is ValueStatus.OBSERVED

    @classmethod
    def unavailable(cls, reason: str, *, currency: str = "") -> Self:
        """Build an absent reading with a stated reason.

        Args:
            reason: Why the reading could not be taken. Required, because
                "unavailable" without one is indistinguishable from a call
                somebody forgot to make.
            currency: The account currency, if it is known despite the failure.

        Returns:
            The absence.

        Raises:
            MT5DataError: If the reason is blank.
        """
        return cls(amount=None, currency=currency, status=ValueStatus.UNAVAILABLE, reason=reason)

    @classmethod
    def not_requested(cls, *, currency: str = "") -> Self:
        """Build a reading the caller chose not to take.

        Args:
            currency: The account currency, if known.

        Returns:
            The absence, distinguished from :meth:`unavailable` because a choice
            somebody made and a probe that failed call for different responses.
        """
        return cls(
            amount=None,
            currency=currency,
            status=ValueStatus.NOT_REQUESTED,
            reason="the caller did not request this reading",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this reading.

        Returns:
            The reading. An absent number is ``null`` rather than ``0``, which is
            the whole point of the type.
        """
        return {
            "kind": self.KIND,
            "amount": self.amount,
            "currency": self.currency,
            "status": str(self.status),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Self:
        """Rebuild a reading from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reading.

        Raises:
            MT5SpecError: If the status is not one this build knows.
            MT5DataError: If the stored reading contradicts itself.
        """
        return cls(
            amount=field_number(payload, "amount"),
            currency=field_str(payload, "currency"),
            status=_value_status(field_str(payload, "status")),
            reason=field_str(payload, "reason"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Balance(AccountValue):
    """Closed-trade equity: what the account would hold with nothing open."""

    KIND: ClassVar[str] = "balance"


@dataclass(frozen=True, slots=True, kw_only=True)
class Equity(AccountValue):
    """Balance plus the floating profit of every open position."""

    KIND: ClassVar[str] = "equity"


@dataclass(frozen=True, slots=True, kw_only=True)
class Margin(AccountValue):
    """The money the broker is currently holding against open positions."""

    KIND: ClassVar[str] = "margin"


@dataclass(frozen=True, slots=True, kw_only=True)
class FreeMargin(AccountValue):
    """What the broker says is available for new positions.

    Taken from the terminal, never computed from equity and margin. Brokers
    differ on the arithmetic - hedged and netting accounts disagree, and
    per-symbol margin rates change the answer - and a derived figure would be
    wrong precisely when an account was near its limit.
    """

    KIND: ClassVar[str] = "free_margin"


@dataclass(frozen=True, slots=True, kw_only=True)
class MarginLevel:
    """Equity as a percentage of margin in use - or the statement that it is not.

    A ratio, not money, so it does not share :class:`AccountValue`'s currency.
    And the one reading in this module that the terminal actively misreports:
    ``0.0`` from MetaTrader means *no margin in use*, which is the opposite of a
    margin level of zero.

    Attributes:
        percent: The level, as a percentage. ``None`` unless observed.
        status: Whether it was read, and if not, why not. ``UNDEFINED`` is the
            member a flat account uses.
        reason: Why there is no number. Required for every absence.

    Raises:
        MT5DataError: If the number and the status disagree.

    Example:
        >>> MarginLevel(percent=845.2).percent
        845.2
        >>> flat = MarginLevel.undefined("no margin in use")
        >>> flat.percent is None
        True
        >>> flat.status
        <ValueStatus.UNDEFINED: 'undefined'>
    """

    KIND: ClassVar[str] = "margin_level"

    percent: float | None = None
    status: ValueStatus = ValueStatus.OBSERVED
    reason: str = ""

    def __post_init__(self) -> None:
        """Refuse a level that disagrees with its own status.

        Raises:
            MT5DataError: If an absent level carries a number, an observed one
                carries none, or an absence states no reason.
        """
        object.__setattr__(self, "reason", self.reason.strip())
        check_value_is_not_invented(
            status=self.status, amount=self.percent, reason=self.reason, name=self.KIND
        )

    @property
    def is_observed(self) -> bool:
        """Return whether a level was actually read."""
        return self.status is ValueStatus.OBSERVED

    @classmethod
    def undefined(cls, reason: str = "no margin is in use") -> MarginLevel:
        """Build the level of an account with no margin in use.

        Args:
            reason: Why it is undefined.

        Returns:
            The undefined level. This, and not ``0.0``, is what a flat account
            has: zero would assert a margin call.
        """
        return cls(percent=None, status=ValueStatus.UNDEFINED, reason=reason)

    @classmethod
    def unavailable(cls, reason: str) -> MarginLevel:
        """Build a level that could not be read.

        Args:
            reason: Why the reading failed.

        Returns:
            The absence, kept apart from :meth:`undefined` because a broker that
            did not answer and an account that is flat are different facts.
        """
        return cls(percent=None, status=ValueStatus.UNAVAILABLE, reason=reason)

    @classmethod
    def from_terminal(cls, percent: float | None, *, margin: float | None) -> MarginLevel:
        """Classify what a terminal reported, using the margin in use to judge.

        Args:
            percent: The terminal's ``margin_level``.
            margin: The terminal's ``margin``, which is what disambiguates a
                reported zero.

        Returns:
            ``UNDEFINED`` when the terminal reported zero with no margin in use,
            ``UNAVAILABLE`` when it reported nothing, and the observed level
            otherwise. This is the whole reason the type exists.
        """
        if percent is None:
            return cls.unavailable("the terminal reported no margin level")
        if percent == 0.0 and (margin is None or margin == 0.0):
            return cls.undefined()
        return cls(percent=percent)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this level.

        Returns:
            The level, with an absent number as ``null``.
        """
        return {
            "kind": self.KIND,
            "percent": self.percent,
            "status": str(self.status),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MarginLevel:
        """Rebuild a level from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The level.

        Raises:
            MT5SpecError: If the status is not one this build knows.
            MT5DataError: If the stored level contradicts itself.
        """
        return cls(
            percent=field_number(payload, "percent"),
            status=_value_status(field_str(payload, "status")),
            reason=field_str(payload, "reason"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountSnapshot:
    """One reading of an account's state, taken through one connection.

    A snapshot, not a live view: it was true when it was taken. Asking again
    produces a new one, because a self-updating account object shared between
    callers is exactly the shared mutable terminal state Module 030 refuses to
    have.

    Attributes:
        connection_id: The session it was read through. Required. Guarantee 4:
            an account reading that does not say which connection produced it can
            be attributed to the wrong account.
        login: The account number the terminal reported.
        server: The broker's trade server name.
        currency: The deposit currency.
        name: The account holder's name, as the broker reports it.
        balance: Closed-trade equity.
        equity: Balance plus floating profit.
        margin: Margin in use.
        free_margin: What the broker says is available.
        margin_level: Equity over margin, or the statement that it is undefined.
        leverage: The account leverage the broker reported.
        trade_allowed: Whether the broker permits trading on this account.
        observed_at: When the reading was taken. Metadata; reaches no digest.
        extra: Everything else the terminal reported.

    Raises:
        MT5SpecError: If the connection identity is blank.

    Example:
        >>> snapshot = AccountSnapshot(
        ...     connection_id="mc-1",
        ...     balance=Balance(amount=10_000.0, currency="USD"),
        ...     equity=Equity(amount=10_120.0, currency="USD"),
        ...     margin_level=MarginLevel.undefined(),
        ... )
        >>> snapshot.snapshot_id.startswith("mn-")
        True
        >>> snapshot.margin_level.is_observed
        False
    """

    connection_id: str
    login: int | None = None
    server: str = ""
    currency: str = ""
    name: str = ""
    balance: Balance = field(default_factory=Balance.not_requested)
    equity: Equity = field(default_factory=Equity.not_requested)
    margin: Margin = field(default_factory=Margin.not_requested)
    free_margin: FreeMargin = field(default_factory=FreeMargin.not_requested)
    margin_level: MarginLevel = field(
        default_factory=lambda: MarginLevel(
            status=ValueStatus.NOT_REQUESTED, reason="the caller did not request this reading"
        )
    )
    leverage: int | None = None
    trade_allowed: bool | None = None
    observed_at: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the text fields and refuse a snapshot with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        if not self.connection_id.strip():
            message = "an MT5 account snapshot must name the connection it was read through"
            raise MT5SpecError(message, context={"login": self.login, "server": self.server})
        object.__setattr__(self, "connection_id", self.connection_id.strip())
        object.__setattr__(self, "server", self.server.strip())
        object.__setattr__(self, "currency", self.currency.strip())
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "extra", sorted_mapping(dict(self.extra)))

    @property
    def snapshot_id(self) -> str:
        """Return this reading's ``mn-`` identity.

        Returns:
            The identifier, derived from the connection, the account and every
            reading. No clock reaches it, so two processes reading the same
            unchanged account agree - which is what makes "has anything moved?"
            a comparison rather than a diff.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return snapshot_identity(
            connection_id=self.connection_id,
            label="account",
            member_ids=(),
            body={
                "login": self.login,
                "server": self.server,
                "currency": self.currency,
                "balance": self.balance.to_dict(),
                "equity": self.equity.to_dict(),
                "margin": self.margin.to_dict(),
                "free_margin": self.free_margin.to_dict(),
                "margin_level": self.margin_level.to_dict(),
                "leverage": self.leverage,
                "trade_allowed": self.trade_allowed,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this snapshot.

        Returns:
            The snapshot, schema-stamped, with every absence rendered as an
            absence.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "login": self.login,
                "server": self.server,
                "currency": self.currency,
                "name": self.name,
                "balance": self.balance.to_dict(),
                "equity": self.equity.to_dict(),
                "margin": self.margin.to_dict(),
                "free_margin": self.free_margin.to_dict(),
                "margin_level": self.margin_level.to_dict(),
                "leverage": self.leverage,
                "trade_allowed": self.trade_allowed,
                "observed_at": (
                    None if self.observed_at is None else timestamp_to_text(self.observed_at)
                ),
                "extra": dict(self.extra),
                "snapshot_id": self.snapshot_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> AccountSnapshot:
        """Rebuild a snapshot from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The snapshot.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 account snapshot")
        trade_allowed = payload.get("trade_allowed")
        return cls(
            connection_id=field_str(payload, "connection_id"),
            login=field_int(payload, "login"),
            server=field_str(payload, "server"),
            currency=field_str(payload, "currency"),
            name=field_str(payload, "name"),
            balance=Balance.from_dict(field_mapping(payload, "balance")),
            equity=Equity.from_dict(field_mapping(payload, "equity")),
            margin=Margin.from_dict(field_mapping(payload, "margin")),
            free_margin=FreeMargin.from_dict(field_mapping(payload, "free_margin")),
            margin_level=MarginLevel.from_dict(field_mapping(payload, "margin_level")),
            leverage=field_int(payload, "leverage"),
            trade_allowed=None if trade_allowed is None else bool(trade_allowed),
            extra=field_mapping(payload, "extra"),
        )

    @classmethod
    def from_terminal(
        cls,
        payload: Mapping[str, Any],
        *,
        connection_id: str,
        observed_at: datetime | None = None,
    ) -> AccountSnapshot:
        """Normalise a terminal's ``account_info`` payload into a snapshot.

        Args:
            payload: The terminal's fields.
            connection_id: The session it was read through.
            observed_at: When the reading was taken.

        Returns:
            The snapshot, with every absent number recorded as an absence rather
            than as zero, and the margin level classified through
            :meth:`MarginLevel.from_terminal`.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        currency = field_str(payload, "currency")
        margin_amount = field_number(payload, "margin")
        consumed = {
            "login",
            "server",
            "currency",
            "name",
            "balance",
            "equity",
            "margin",
            "margin_free",
            "margin_level",
            "leverage",
            "trade_allowed",
        }
        trade_allowed = payload.get("trade_allowed")
        return cls(
            connection_id=connection_id,
            login=field_int(payload, "login"),
            server=field_str(payload, "server"),
            currency=currency,
            name=field_str(payload, "name"),
            balance=_money(Balance, field_number(payload, "balance"), currency, "balance"),
            equity=_money(Equity, field_number(payload, "equity"), currency, "equity"),
            margin=_money(Margin, margin_amount, currency, "margin"),
            free_margin=_money(
                FreeMargin, field_number(payload, "margin_free"), currency, "free margin"
            ),
            margin_level=MarginLevel.from_terminal(
                field_number(payload, "margin_level"), margin=margin_amount
            ),
            leverage=field_int(payload, "leverage"),
            trade_allowed=None if trade_allowed is None else bool(trade_allowed),
            observed_at=observed_at,
            extra={key: value for key, value in payload.items() if key not in consumed},
        )


@runtime_checkable
class MT5Account(Protocol):
    """The account-state seam.

    One method, because there is one question: what does the broker say this
    account holds right now. Anything derived from the answer - exposure limits,
    position sizing, a margin-call warning - belongs above this layer, where the
    threshold that produced it can be attributed to whoever chose it.
    """

    def snapshot(self) -> AccountSnapshot:
        """Return the current account state.

        Returns:
            The reading, with every figure the broker did not supply recorded as
            an explained absence rather than as zero.

        Raises:
            MT5CapabilityError: If the adapter does not declare account access.
            MT5ConnectionError: If the connection is not open.
        """
        ...


def _money[T: AccountValue](kind: type[T], amount: float | None, currency: str, label: str) -> T:
    """Build a money reading, recording an absence as an absence.

    Args:
        kind: Which reading is being built.
        amount: What the terminal reported, or ``None``.
        currency: The account currency.
        label: The reading's name, for the absence reason.

    Returns:
        The reading, observed when a number came back and ``UNAVAILABLE`` with a
        stated reason when none did. Never zero-filled.
    """
    if amount is None:
        return kind.unavailable(f"the terminal reported no {label}", currency=currency)
    return kind(amount=amount, currency=currency)


def _value_status(text: str) -> ValueStatus:
    """Parse a stored value status, refusing one this build does not know.

    Args:
        text: The stored value.

    Returns:
        The status.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return ValueStatus(text)
    except ValueError as exc:
        message = "a stored MT5 value status is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc
