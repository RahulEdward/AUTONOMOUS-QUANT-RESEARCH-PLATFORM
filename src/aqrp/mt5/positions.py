"""Positions, orders and deals - three identities that must never merge.

Guarantee 14: *order, deal and position identities remain distinct.*

That guarantee sounds like tidiness and is not. In MetaTrader the three tickets
are three different numbers with three different lifetimes, and they routinely
coincide in ways that make a careless connector look correct for months:

* On a netting account the **position ticket equals the ticket of the order that
  opened it**. Code that treated them as one number works perfectly - until it
  meets a hedging account, where they are unrelated, and every position it
  reports is attributed to the wrong order.
* A single position accumulates **many deals**: the one that opened it, the ones
  that added to it, the one that closed it. A position with one deal ticket on it
  has lost the rest of its own history.
* A **deal** can exist with no surviving position (it closed one) and an
  **order** can exist with no deal at all (it is working, or it was cancelled).

So there are three record types here, each carrying its own ticket, and the
cross-references between them are separate fields with separate names. Nothing in
this module derives one ticket from another.

**All three are snapshots.** A position record is what the broker said at the
moment it was read. It does not update, it does not track, and it has no
``current_profit`` that changes when you look at it again - because a record that
mutated would be shared mutable terminal state, and because a profit figure whose
timestamp is unknown is a figure nobody can reconcile against anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.mt5.enums import (
    MT5DealDirection,
    MT5OrderKind,
    MT5PositionDirection,
)
from aqrp.mt5.errors import MT5SpecError
from aqrp.mt5.identity import snapshot_identity
from aqrp.mt5.serialization import (
    MT5TimeBase,
    field_documents,
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    require_text,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = [
    "DealSnapshot",
    "MT5Deal",
    "MT5Order",
    "MT5Position",
    "OrderSnapshot",
    "PositionSnapshot",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Position:
    """One open position, as the broker reported it at one moment.

    Attributes:
        ticket: The **position** ticket. Its own number, never taken from an
            order or a deal even on a netting account where they coincide.
        symbol: The broker's spelling.
        direction: Long or short.
        volume: The size currently held, in lots.
        open_price: The price the position is held at, as the broker states it -
            which on an averaged netting position is not any price that was ever
            traded, and is the broker's figure rather than one computed here.
        current_price: The broker's valuation price at the moment of reading.
        stop_loss: The server-side stop, exactly as the broker holds it.
            ``None`` when there is none - never ``0.0``, which MetaTrader uses
            for "unset" and which a reader would otherwise take as a stop at
            zero.
        take_profit: The server-side target, on the same terms.
        profit: The floating profit the broker reported. A reading, not a
            calculation: broker profit arithmetic includes swap and commission
            conventions this layer does not model.
        swap: Accumulated swap.
        commission: Commission charged, where the broker reports it here.
        magic: The expert identifier carried on the position, preserved because
            it is where a caller's idempotency token usually ends up.
        comment: The broker-side comment, verbatim.
        opened_time_raw: The broker's own integer for the open time.
        opened_at: That integer resolved under a declared time base.
        external_id: The exchange's own identifier, where there is one.

    Raises:
        MT5SpecError: If the symbol is blank or the ticket is not positive.

    Example:
        >>> position = MT5Position(
        ...     ticket=123456, symbol="EURUSD", direction=MT5PositionDirection.LONG, volume=0.1
        ... )
        >>> position.stop_loss is None
        True
    """

    ticket: int
    symbol: str
    direction: MT5PositionDirection
    volume: float
    open_price: float | None = None
    current_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    profit: float | None = None
    swap: float | None = None
    commission: float | None = None
    magic: int | None = None
    comment: str = ""
    opened_time_raw: int | None = None
    opened_at: datetime | None = None
    external_id: str = ""

    def __post_init__(self) -> None:
        """Normalise the symbol and refuse an impossible ticket or volume.

        Raises:
            MT5SpecError: If the symbol is blank, the ticket is not positive, or
                the volume is not positive. A position of zero volume is not a
                position; it is a record of one that closed.
        """
        object.__setattr__(
            self, "symbol", require_text(self.symbol, field="symbol", subject="an MT5 position")
        )
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(self, "external_id", self.external_id.strip())
        if self.ticket <= 0:
            message = "an MT5 position ticket must be positive"
            raise MT5SpecError(message, context={"symbol": self.symbol, "ticket": self.ticket})
        if self.volume <= 0:
            message = "an MT5 position volume must be positive"
            raise MT5SpecError(message, context={"symbol": self.symbol, "volume": self.volume})

    @property
    def has_stop(self) -> bool:
        """Return whether the broker holds a server-side stop for this position.

        Returns:
            ``True`` only when a stop is actually set. MetaTrader reports an
            unset stop as ``0.0``; :meth:`from_terminal` turns that into ``None``
            so this answer is about the broker's state rather than about a
            sentinel.
        """
        return self.stop_loss is not None

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this position.

        Returns:
            The position, with unset stops as ``null``.
        """
        return {
            "ticket": self.ticket,
            "symbol": self.symbol,
            "direction": str(self.direction),
            "volume": self.volume,
            "open_price": self.open_price,
            "current_price": self.current_price,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "profit": self.profit,
            "swap": self.swap,
            "commission": self.commission,
            "magic": self.magic,
            "comment": self.comment,
            "opened_time_raw": self.opened_time_raw,
            "opened_at": None if self.opened_at is None else timestamp_to_text(self.opened_at),
            "external_id": self.external_id,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Position:
        """Rebuild a position from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The position.

        Raises:
            MT5SpecError: If a required field is absent or malformed.
        """
        opened = payload.get("opened_at")
        return cls(
            ticket=_ticket(payload, "ticket", subject="a position"),
            symbol=field_str(payload, "symbol"),
            direction=_direction(field_str(payload, "direction")),
            volume=_required_number(payload, "volume", subject="a position"),
            open_price=field_number(payload, "open_price"),
            current_price=field_number(payload, "current_price"),
            stop_loss=field_number(payload, "stop_loss"),
            take_profit=field_number(payload, "take_profit"),
            profit=field_number(payload, "profit"),
            swap=field_number(payload, "swap"),
            commission=field_number(payload, "commission"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            opened_time_raw=field_int(payload, "opened_time_raw"),
            opened_at=None
            if opened is None
            else timestamp_from_text(str(opened), field="opened_at"),
            external_id=field_str(payload, "external_id"),
        )

    @classmethod
    def from_terminal(cls, payload: Mapping[str, Any], *, time_base: MT5TimeBase) -> MT5Position:
        """Normalise one terminal position record.

        Args:
            payload: The terminal's fields.
            time_base: The declared conversion for the open time.

        Returns:
            The position, with MetaTrader's ``type`` mapped onto a direction and
            its ``0.0`` stop and target sentinels turned into ``None``.

        Raises:
            MT5SpecError: If the record names no symbol or carries no ticket.
        """
        raw_time = field_int(payload, "time")
        direction = (
            MT5PositionDirection.SHORT
            if int(payload.get("type", 0) or 0) == 1
            else MT5PositionDirection.LONG
        )
        return cls(
            ticket=_ticket(payload, "ticket", subject="a position"),
            symbol=field_str(payload, "symbol"),
            direction=direction,
            volume=_required_number(payload, "volume", subject="a position"),
            open_price=field_number(payload, "price_open"),
            current_price=field_number(payload, "price_current"),
            stop_loss=_optional_level(payload, "sl"),
            take_profit=_optional_level(payload, "tp"),
            profit=field_number(payload, "profit"),
            swap=field_number(payload, "swap"),
            commission=field_number(payload, "commission"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            opened_time_raw=raw_time,
            opened_at=None if raw_time is None else time_base.resolve(raw_time),
            external_id=field_str(payload, "external_id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Order:
    """One working or historical order, as the broker reported it.

    An order is not a position and not a deal. It may have executed in part, in
    full, or not at all; it may point at a position that does not exist yet, or
    at one that already closed.

    Attributes:
        ticket: The **order** ticket. Its own number.
        symbol: The broker's spelling.
        kind: The order type, in MetaTrader's taxonomy.
        volume_initial: What was originally requested.
        volume_current: What remains unfilled. The pair is kept because their
            difference is the filled quantity, and a single ``volume`` field
            would erase a partial fill - guarantee 13.
        price_open: The order's own price - the limit, the stop, or the price a
            market order was sent at.
        stop_loss: The attached server-side stop, or ``None``.
        take_profit: The attached server-side target, or ``None``.
        price_current: The broker's market price at the moment of reading.
        position_ticket: The position this order relates to, when the broker
            states one. A **separate field**, never assumed equal to
            :attr:`ticket` - on hedging accounts they are unrelated numbers.
        magic: The expert identifier.
        comment: The broker-side comment, verbatim.
        state: The broker's own order-state text, preserved rather than mapped:
            broker state vocabularies differ and a lossy mapping is worse than
            a string a human can read.
        setup_time_raw: The broker's integer for when the order was set up.
        setup_at: That integer resolved under a declared time base.

    Raises:
        MT5SpecError: If the symbol is blank or the ticket is not positive.

    Example:
        >>> order = MT5Order(
        ...     ticket=987654,
        ...     symbol="EURUSD",
        ...     kind=MT5OrderKind.BUY_LIMIT,
        ...     volume_initial=1.0,
        ...     volume_current=0.4,
        ... )
        >>> order.volume_filled
        0.6
        >>> order.is_partially_filled
        True
    """

    ticket: int
    symbol: str
    kind: MT5OrderKind
    volume_initial: float
    volume_current: float | None = None
    price_open: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    price_current: float | None = None
    position_ticket: int | None = None
    magic: int | None = None
    comment: str = ""
    state: str = ""
    setup_time_raw: int | None = None
    setup_at: datetime | None = None

    def __post_init__(self) -> None:
        """Normalise the symbol and refuse an impossible ticket or volume.

        Raises:
            MT5SpecError: If the symbol is blank, the ticket is not positive, the
                initial volume is not positive, or the remaining volume exceeds
                the initial one - which would mean the order grew.
        """
        object.__setattr__(
            self, "symbol", require_text(self.symbol, field="symbol", subject="an MT5 order")
        )
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(self, "state", self.state.strip())
        if self.ticket <= 0:
            message = "an MT5 order ticket must be positive"
            raise MT5SpecError(message, context={"symbol": self.symbol, "ticket": self.ticket})
        if self.volume_initial <= 0:
            message = "an MT5 order's initial volume must be positive"
            raise MT5SpecError(
                message, context={"symbol": self.symbol, "volume_initial": self.volume_initial}
            )
        if self.volume_current is not None and self.volume_current > self.volume_initial:
            message = "an MT5 order has more volume remaining than it was placed for"
            raise MT5SpecError(
                message,
                context={
                    "symbol": self.symbol,
                    "ticket": self.ticket,
                    "volume_initial": self.volume_initial,
                    "volume_current": self.volume_current,
                },
            )

    @property
    def volume_filled(self) -> float | None:
        """Return how much of the order has executed.

        Returns:
            ``volume_initial - volume_current``, or ``None`` when the broker did
            not report a remaining volume. ``None`` rather than assuming zero
            fill: an unreported remainder is unknown, and reporting it as unfilled
            would understate a position.
        """
        if self.volume_current is None:
            return None
        return self.volume_initial - self.volume_current

    @property
    def is_partially_filled(self) -> bool:
        """Return whether the order has executed in part but not in full.

        Returns:
            ``True`` when some volume has filled and some remains. Guarantee 13:
            a partial fill is a state with its own name, not a fill with a
            footnote.
        """
        filled = self.volume_filled
        return filled is not None and 0 < filled < self.volume_initial

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this order.

        Returns:
            The order, with the two volumes as separate fields.
        """
        return {
            "ticket": self.ticket,
            "symbol": self.symbol,
            "kind": str(self.kind),
            "volume_initial": self.volume_initial,
            "volume_current": self.volume_current,
            "price_open": self.price_open,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "price_current": self.price_current,
            "position_ticket": self.position_ticket,
            "magic": self.magic,
            "comment": self.comment,
            "state": self.state,
            "setup_time_raw": self.setup_time_raw,
            "setup_at": None if self.setup_at is None else timestamp_to_text(self.setup_at),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Order:
        """Rebuild an order from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The order.

        Raises:
            MT5SpecError: If a required field is absent or malformed.
        """
        setup = payload.get("setup_at")
        return cls(
            ticket=_ticket(payload, "ticket", subject="an order"),
            symbol=field_str(payload, "symbol"),
            kind=_order_kind(field_str(payload, "kind")),
            volume_initial=_required_number(payload, "volume_initial", subject="an order"),
            volume_current=field_number(payload, "volume_current"),
            price_open=field_number(payload, "price_open"),
            stop_loss=field_number(payload, "stop_loss"),
            take_profit=field_number(payload, "take_profit"),
            price_current=field_number(payload, "price_current"),
            position_ticket=field_int(payload, "position_ticket"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            state=field_str(payload, "state"),
            setup_time_raw=field_int(payload, "setup_time_raw"),
            setup_at=None if setup is None else timestamp_from_text(str(setup), field="setup_at"),
        )

    @classmethod
    def from_terminal(cls, payload: Mapping[str, Any], *, time_base: MT5TimeBase) -> MT5Order:
        """Normalise one terminal order record.

        Args:
            payload: The terminal's fields.
            time_base: The declared conversion for the setup time.

        Returns:
            The order, with MetaTrader's numeric ``type`` mapped onto a named
            kind and the position ticket kept as its own field.

        Raises:
            MT5SpecError: If the record carries no ticket or symbol.
        """
        raw_time = field_int(payload, "time_setup")
        return cls(
            ticket=_ticket(payload, "ticket", subject="an order"),
            symbol=field_str(payload, "symbol"),
            kind=_order_kind_from_code(payload.get("type")),
            volume_initial=_required_number(payload, "volume_initial", subject="an order"),
            volume_current=field_number(payload, "volume_current"),
            price_open=field_number(payload, "price_open"),
            stop_loss=_optional_level(payload, "sl"),
            take_profit=_optional_level(payload, "tp"),
            price_current=field_number(payload, "price_current"),
            position_ticket=field_int(payload, "position_id"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            state=field_str(payload, "state"),
            setup_time_raw=raw_time,
            setup_at=None if raw_time is None else time_base.resolve(raw_time),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Deal:
    """One executed deal, as the broker recorded it.

    A deal is the only one of the three that is a *fact about the past*: it
    happened, at a price, for a volume, at a time. Positions and orders describe
    current state; a deal describes an event.

    Attributes:
        ticket: The **deal** ticket. Its own number.
        symbol: The broker's spelling.
        direction: What the deal did to a position - in, out, or a reversal.
        volume: The executed volume.
        price: The executed price.
        order_ticket: The order this deal came from, when the broker states one.
            A separate field from :attr:`ticket`.
        position_ticket: The position it affected, when the broker states one.
            Also separate. The three tickets are three numbers.
        profit: The realised profit the broker attributed to it.
        commission: Commission charged on it.
        swap: Swap charged on it.
        fee: Any other fee the broker reported.
        magic: The expert identifier.
        comment: The broker-side comment, verbatim.
        executed_time_raw: The broker's integer for the execution time.
        executed_at: That integer resolved under a declared time base.
        external_id: The exchange's own identifier, where there is one.

    Raises:
        MT5SpecError: If the symbol is blank or the ticket is not positive.

    Example:
        >>> deal = MT5Deal(
        ...     ticket=555,
        ...     symbol="EURUSD",
        ...     direction=MT5DealDirection.IN,
        ...     volume=0.1,
        ...     price=1.085,
        ...     order_ticket=444,
        ...     position_ticket=333,
        ... )
        >>> (deal.ticket, deal.order_ticket, deal.position_ticket)
        (555, 444, 333)
    """

    ticket: int
    symbol: str
    direction: MT5DealDirection = MT5DealDirection.OTHER
    volume: float | None = None
    price: float | None = None
    order_ticket: int | None = None
    position_ticket: int | None = None
    profit: float | None = None
    commission: float | None = None
    swap: float | None = None
    fee: float | None = None
    magic: int | None = None
    comment: str = ""
    executed_time_raw: int | None = None
    executed_at: datetime | None = None
    external_id: str = ""

    def __post_init__(self) -> None:
        """Normalise the symbol and refuse an impossible ticket.

        Raises:
            MT5SpecError: If the symbol is blank or the ticket is not positive.
        """
        object.__setattr__(
            self, "symbol", require_text(self.symbol, field="symbol", subject="an MT5 deal")
        )
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(self, "external_id", self.external_id.strip())
        if self.ticket <= 0:
            message = "an MT5 deal ticket must be positive"
            raise MT5SpecError(message, context={"symbol": self.symbol, "ticket": self.ticket})

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this deal.

        Returns:
            The deal, with all three tickets present as separate fields.
        """
        return {
            "ticket": self.ticket,
            "symbol": self.symbol,
            "direction": str(self.direction),
            "volume": self.volume,
            "price": self.price,
            "order_ticket": self.order_ticket,
            "position_ticket": self.position_ticket,
            "profit": self.profit,
            "commission": self.commission,
            "swap": self.swap,
            "fee": self.fee,
            "magic": self.magic,
            "comment": self.comment,
            "executed_time_raw": self.executed_time_raw,
            "executed_at": (
                None if self.executed_at is None else timestamp_to_text(self.executed_at)
            ),
            "external_id": self.external_id,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Deal:
        """Rebuild a deal from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The deal.

        Raises:
            MT5SpecError: If a required field is absent or malformed.
        """
        executed = payload.get("executed_at")
        return cls(
            ticket=_ticket(payload, "ticket", subject="a deal"),
            symbol=field_str(payload, "symbol"),
            direction=_deal_direction(field_str(payload, "direction")),
            volume=field_number(payload, "volume"),
            price=field_number(payload, "price"),
            order_ticket=field_int(payload, "order_ticket"),
            position_ticket=field_int(payload, "position_ticket"),
            profit=field_number(payload, "profit"),
            commission=field_number(payload, "commission"),
            swap=field_number(payload, "swap"),
            fee=field_number(payload, "fee"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            executed_time_raw=field_int(payload, "executed_time_raw"),
            executed_at=(
                None
                if executed is None
                else timestamp_from_text(str(executed), field="executed_at")
            ),
            external_id=field_str(payload, "external_id"),
        )

    @classmethod
    def from_terminal(cls, payload: Mapping[str, Any], *, time_base: MT5TimeBase) -> MT5Deal:
        """Normalise one terminal deal record.

        Args:
            payload: The terminal's fields.
            time_base: The declared conversion for the execution time.

        Returns:
            The deal, with MetaTrader's ``entry`` mapped onto a direction and its
            ``order`` and ``position_id`` kept as separate tickets.

        Raises:
            MT5SpecError: If the record carries no ticket or symbol.
        """
        raw_time = field_int(payload, "time")
        return cls(
            ticket=_ticket(payload, "ticket", subject="a deal"),
            symbol=field_str(payload, "symbol"),
            direction=_deal_direction_from_code(payload.get("entry")),
            volume=field_number(payload, "volume"),
            price=field_number(payload, "price"),
            order_ticket=field_int(payload, "order"),
            position_ticket=field_int(payload, "position_id"),
            profit=field_number(payload, "profit"),
            commission=field_number(payload, "commission"),
            swap=field_number(payload, "swap"),
            fee=field_number(payload, "fee"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            executed_time_raw=raw_time,
            executed_at=None if raw_time is None else time_base.resolve(raw_time),
            external_id=field_str(payload, "external_id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionSnapshot:
    """Every position a connection reported at one moment.

    Attributes:
        connection_id: The session it was read through. Required.
        positions: The positions, in the order the terminal listed them. Not
            sorted: a terminal's ordering is a fact about the terminal.
        time_base: The declared conversion the timestamps were resolved under.
        observed_at: When the reading was taken. Metadata; reaches no digest.

    Raises:
        MT5SpecError: If the connection identity is blank.

    Example:
        >>> snapshot = PositionSnapshot(connection_id="mc-1")
        >>> snapshot.count
        0
        >>> snapshot.snapshot_id.startswith("mn-")
        True
    """

    connection_id: str
    positions: tuple[MT5Position, ...] = ()
    time_base: MT5TimeBase = field(default_factory=MT5TimeBase)
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        """Freeze the sequence and refuse a snapshot with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        object.__setattr__(
            self,
            "connection_id",
            require_text(self.connection_id, field="connection_id", subject="a position snapshot"),
        )
        object.__setattr__(self, "positions", tuple(self.positions))

    @property
    def count(self) -> int:
        """Return how many positions were reported."""
        return len(self.positions)

    @property
    def tickets(self) -> tuple[int, ...]:
        """Return the position tickets, in the order they were reported."""
        return tuple(position.ticket for position in self.positions)

    def by_symbol(self, symbol: str) -> tuple[MT5Position, ...]:
        """Return the reported positions in one symbol.

        Args:
            symbol: The broker's spelling.

        Returns:
            The matching positions, in reported order. A lookup, not a
            selection: it filters on an exact name the caller supplied and
            makes no judgement about any of them.
        """
        wanted = symbol.strip()
        return tuple(position for position in self.positions if position.symbol == wanted)

    @property
    def snapshot_id(self) -> str:
        """Return this reading's ``mn-`` identity.

        Returns:
            The identifier, derived from the connection and every position in
            reported order. No clock reaches it.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return snapshot_identity(
            connection_id=self.connection_id,
            label="positions",
            member_ids=[str(position.ticket) for position in self.positions],
            body={"positions": [position.to_dict() for position in self.positions]},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this snapshot.

        Returns:
            The snapshot, schema-stamped.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "positions": [position.to_dict() for position in self.positions],
                "time_base": self.time_base.to_dict(),
                "observed_at": (
                    None if self.observed_at is None else timestamp_to_text(self.observed_at)
                ),
                "count": self.count,
                "snapshot_id": self.snapshot_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> PositionSnapshot:
        """Rebuild a snapshot from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The snapshot.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 position snapshot")
        return cls(
            connection_id=field_str(payload, "connection_id"),
            positions=tuple(
                MT5Position.from_dict(row) for row in field_documents(payload, "positions")
            ),
            time_base=MT5TimeBase.from_dict(field_mapping(payload, "time_base")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderSnapshot:
    """Every order a connection reported at one moment.

    Attributes:
        connection_id: The session it was read through. Required.
        orders: The orders, in the order the terminal listed them.
        time_base: The declared conversion the timestamps were resolved under.
        observed_at: When the reading was taken. Metadata; reaches no digest.

    Raises:
        MT5SpecError: If the connection identity is blank.
    """

    connection_id: str
    orders: tuple[MT5Order, ...] = ()
    time_base: MT5TimeBase = field(default_factory=MT5TimeBase)
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        """Freeze the sequence and refuse a snapshot with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        object.__setattr__(
            self,
            "connection_id",
            require_text(self.connection_id, field="connection_id", subject="an order snapshot"),
        )
        object.__setattr__(self, "orders", tuple(self.orders))

    @property
    def count(self) -> int:
        """Return how many orders were reported."""
        return len(self.orders)

    @property
    def tickets(self) -> tuple[int, ...]:
        """Return the order tickets, in the order they were reported."""
        return tuple(order.ticket for order in self.orders)

    @property
    def snapshot_id(self) -> str:
        """Return this reading's ``mn-`` identity.

        Returns:
            The identifier, derived from the connection and every order in
            reported order.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return snapshot_identity(
            connection_id=self.connection_id,
            label="orders",
            member_ids=[str(order.ticket) for order in self.orders],
            body={"orders": [order.to_dict() for order in self.orders]},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this snapshot.

        Returns:
            The snapshot, schema-stamped.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "orders": [order.to_dict() for order in self.orders],
                "time_base": self.time_base.to_dict(),
                "observed_at": (
                    None if self.observed_at is None else timestamp_to_text(self.observed_at)
                ),
                "count": self.count,
                "snapshot_id": self.snapshot_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> OrderSnapshot:
        """Rebuild a snapshot from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The snapshot.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 order snapshot")
        return cls(
            connection_id=field_str(payload, "connection_id"),
            orders=tuple(MT5Order.from_dict(row) for row in field_documents(payload, "orders")),
            time_base=MT5TimeBase.from_dict(field_mapping(payload, "time_base")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DealSnapshot:
    """Every deal a connection reported for one window.

    Unlike the other two snapshots this one describes a *window of history*
    rather than current state, so it carries the window - and, as everywhere in
    this module, the requested window is a separate thing from what came back.

    Attributes:
        connection_id: The session it was read through. Required.
        deals: The deals, in the order the terminal listed them.
        time_base: The declared conversion the timestamps were resolved under.
        requested_start: The window's inclusive lower bound, as asked for.
        requested_end: The window's exclusive upper bound, as asked for.
        observed_at: When the reading was taken. Metadata; reaches no digest.

    Raises:
        MT5SpecError: If the connection identity is blank.
    """

    connection_id: str
    deals: tuple[MT5Deal, ...] = ()
    time_base: MT5TimeBase = field(default_factory=MT5TimeBase)
    requested_start: datetime | None = None
    requested_end: datetime | None = None
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        """Freeze the sequence and refuse a snapshot with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        object.__setattr__(
            self,
            "connection_id",
            require_text(self.connection_id, field="connection_id", subject="a deal snapshot"),
        )
        object.__setattr__(self, "deals", tuple(self.deals))

    @property
    def count(self) -> int:
        """Return how many deals were reported."""
        return len(self.deals)

    @property
    def tickets(self) -> tuple[int, ...]:
        """Return the deal tickets, in the order they were reported."""
        return tuple(deal.ticket for deal in self.deals)

    def for_position(self, position_ticket: int) -> tuple[MT5Deal, ...]:
        """Return every reported deal that names one position.

        Args:
            position_ticket: The position's own ticket.

        Returns:
            The matching deals, in reported order. A position typically has
            several - the one that opened it and the ones that closed it - which
            is why a position record carries no single deal ticket.
        """
        return tuple(deal for deal in self.deals if deal.position_ticket == position_ticket)

    @property
    def snapshot_id(self) -> str:
        """Return this reading's ``mn-`` identity.

        Returns:
            The identifier, derived from the connection, the requested window and
            every deal in reported order. The window is inside it because two
            deal listings over two windows are two different readings even when
            they happen to contain the same deals.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return snapshot_identity(
            connection_id=self.connection_id,
            label="deals",
            member_ids=[str(deal.ticket) for deal in self.deals],
            body={
                "requested_start": (
                    None
                    if self.requested_start is None
                    else timestamp_to_text(self.requested_start)
                ),
                "requested_end": (
                    None if self.requested_end is None else timestamp_to_text(self.requested_end)
                ),
                "deals": [deal.to_dict() for deal in self.deals],
            },
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this snapshot.

        Returns:
            The snapshot, schema-stamped, with the requested window present as
            its own fields.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "deals": [deal.to_dict() for deal in self.deals],
                "time_base": self.time_base.to_dict(),
                "requested_start": (
                    None
                    if self.requested_start is None
                    else timestamp_to_text(self.requested_start)
                ),
                "requested_end": (
                    None if self.requested_end is None else timestamp_to_text(self.requested_end)
                ),
                "observed_at": (
                    None if self.observed_at is None else timestamp_to_text(self.observed_at)
                ),
                "count": self.count,
                "snapshot_id": self.snapshot_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> DealSnapshot:
        """Rebuild a snapshot from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The snapshot.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 deal snapshot")
        start = payload.get("requested_start")
        end = payload.get("requested_end")
        return cls(
            connection_id=field_str(payload, "connection_id"),
            deals=tuple(MT5Deal.from_dict(row) for row in field_documents(payload, "deals")),
            time_base=MT5TimeBase.from_dict(field_mapping(payload, "time_base")),
            requested_start=(
                None if start is None else timestamp_from_text(str(start), field="requested_start")
            ),
            requested_end=(
                None if end is None else timestamp_from_text(str(end), field="requested_end")
            ),
        )


#: MetaTrader's numeric order types, in its own order. A tuple rather than a
#: mapping so the index *is* the broker's code, which is how the terminal
#: reports it.
_ORDER_KINDS: tuple[MT5OrderKind, ...] = (
    MT5OrderKind.BUY,
    MT5OrderKind.SELL,
    MT5OrderKind.BUY_LIMIT,
    MT5OrderKind.SELL_LIMIT,
    MT5OrderKind.BUY_STOP,
    MT5OrderKind.SELL_STOP,
    MT5OrderKind.BUY_STOP_LIMIT,
    MT5OrderKind.SELL_STOP_LIMIT,
)

#: MetaTrader's deal entry codes, in its own order.
_DEAL_DIRECTIONS: tuple[MT5DealDirection, ...] = (
    MT5DealDirection.IN,
    MT5DealDirection.OUT,
    MT5DealDirection.IN_OUT,
)


def _ticket(payload: Mapping[str, Any], key: str, *, subject: str) -> int:
    """Read a required ticket out of a payload.

    Args:
        payload: The record.
        key: The field name.
        subject: What is being built, for the error message.

    Returns:
        The ticket.

    Raises:
        MT5SpecError: If the ticket is absent or is not an integer. Absent is
            refused rather than defaulted, because a ticket of zero is a ticket
            the broker never issued and every cross-reference to it would be
            wrong.
    """
    value = field_int(payload, key)
    if value is None:
        message = f"{subject} carries no {key}"
        raise MT5SpecError(message, context={"field": key, "keys": sorted(payload)})
    return value


def _required_number(payload: Mapping[str, Any], key: str, *, subject: str) -> float:
    """Read a required number out of a payload.

    Args:
        payload: The record.
        key: The field name.
        subject: What is being built, for the error message.

    Returns:
        The number.

    Raises:
        MT5SpecError: If it is absent or is not a number.
    """
    value = field_number(payload, key)
    if value is None:
        message = f"{subject} carries no {key}"
        raise MT5SpecError(message, context={"field": key, "keys": sorted(payload)})
    return value


def _optional_level(payload: Mapping[str, Any], key: str) -> float | None:
    """Read a stop or target level, reading MetaTrader's ``0.0`` as unset.

    Args:
        payload: The record.
        key: The field name - ``sl`` or ``tp``.

    Returns:
        The level, or ``None`` when the broker holds none. MetaTrader reports an
        unset stop as ``0.0``, and a reader that took that literally would see a
        stop at zero on every position that has none - which on a chart is a
        catastrophic-looking risk that does not exist.

    Raises:
        MT5SpecError: If the value is present and is not a number.
    """
    value = field_number(payload, key)
    if value is None or value == 0.0:
        return None
    return value


def _direction(text: str) -> MT5PositionDirection:
    """Parse a stored position direction.

    Args:
        text: The stored value.

    Returns:
        The direction.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5PositionDirection(text)
    except ValueError as exc:
        message = "a stored MT5 position direction is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _order_kind(text: str) -> MT5OrderKind:
    """Parse a stored order kind.

    Args:
        text: The stored value.

    Returns:
        The kind.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5OrderKind(text)
    except ValueError as exc:
        message = "a stored MT5 order kind is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _order_kind_from_code(code: object) -> MT5OrderKind:
    """Map MetaTrader's numeric order type onto a named kind.

    Args:
        code: The terminal's ``type`` field.

    Returns:
        The named kind.

    Raises:
        MT5SpecError: If the code is outside the range this build knows. Refused
            rather than defaulted to ``BUY``: an unrecognised order type
            silently recorded as a market buy is the most dangerous default in
            this package.
    """
    if isinstance(code, bool) or not isinstance(code, int) or not 0 <= code < len(_ORDER_KINDS):
        message = "an MT5 order type code is not one this build knows"
        raise MT5SpecError(
            message, context={"found": repr(code), "known": list(range(len(_ORDER_KINDS)))}
        )
    return _ORDER_KINDS[code]


def _deal_direction(text: str) -> MT5DealDirection:
    """Parse a stored deal direction.

    Args:
        text: The stored value.

    Returns:
        The direction.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5DealDirection(text)
    except ValueError as exc:
        message = "a stored MT5 deal direction is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _deal_direction_from_code(code: object) -> MT5DealDirection:
    """Map MetaTrader's deal entry code onto a named direction.

    Args:
        code: The terminal's ``entry`` field.

    Returns:
        The named direction, or ``OTHER`` for a code outside the three this
        build knows. ``OTHER`` rather than a refusal here, because MetaTrader
        genuinely emits broker-side adjustment entries this vocabulary does not
        name, and recording one as ``OTHER`` loses nothing - unlike an order
        type, where the wrong guess would be a direction.
    """
    if isinstance(code, bool) or not isinstance(code, int):
        return MT5DealDirection.OTHER
    if 0 <= code < len(_DEAL_DIRECTIONS):
        return _DEAL_DIRECTIONS[code]
    return MT5DealDirection.OTHER
