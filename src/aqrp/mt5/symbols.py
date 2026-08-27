"""Symbols: what the broker calls them, and what its contract actually says.

Two things.

:class:`SymbolInfo`
    The broker's contract specification for one symbol, recorded verbatim. Digits
    and point size, tick size and tick value, the volume minimum, maximum and
    step, the contract size, the stops level, the trading mode. Every one of
    these is a *broker* fact and every one of them differs between brokers for
    the same instrument.

:class:`SymbolResolver`
    Looks a symbol up, and says what it found.

**Why resolution is its own thing.** "EURUSD" is not a symbol. It is a name that
several brokers spell differently - ``EURUSD``, ``EURUSD.r``, ``EURUSDm``,
``EURUSD_i``, ``EURUSD-5`` - and that some of them do not offer at all. Worse,
MetaTrader distinguishes *known* from *selected*: a symbol the broker offers but
which is not in Market Watch answers data calls with nothing at all, and that
nothing looks exactly like a quiet market.

So :class:`SymbolResolver` returns a
:class:`~aqrp.mt5.enums.MT5SymbolAvailability` alongside whatever it found, and
the four members of that vocabulary are four different situations with four
different remedies. It is deliberately **not** a fuzzy matcher: it does not try
``EURUSD.r`` when asked for ``EURUSD``, because a resolver that guessed would
eventually route an order to an instrument nobody named. Aliases are supplied by
the caller, explicitly, and recorded.

**Selecting is an action, and the caller takes it.** :meth:`SymbolResolver.select`
puts a symbol into Market Watch, which changes terminal state - so it is a method
somebody calls on purpose, never something that happens automatically inside a
data fetch. A fetch that silently selected would mutate the terminal a human is
also looking at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.mt5.enums import MT5Capability, MT5Operation, MT5SymbolAvailability
from aqrp.mt5.errors import MT5SpecError, MT5SymbolError
from aqrp.mt5.serialization import (
    field_bool,
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.mt5.capabilities import MT5Capabilities
    from aqrp.mt5.connection import MT5Connection

__all__ = ["SymbolInfo", "SymbolResolver"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SymbolInfo:
    """One broker's contract specification for one symbol.

    Every field is what the broker said. Nothing is defaulted to a "typical"
    value, because there is no typical value: the same instrument has a different
    contract size, a different tick value and a different stops level at every
    broker, and a specification filled in from a plausible guess is the input to
    an order the broker will refuse for reasons nobody can see.

    Attributes:
        symbol: The broker's own spelling. The canonical key everywhere.
        availability: What the resolver found when it looked.
        description: The broker's description text.
        base_currency: The base currency, as the broker names it.
        profit_currency: The currency profit is denominated in.
        margin_currency: The currency margin is held in.
        digits: Price decimal places. ``None`` when unreported - not ``5``.
        point: The value of one point.
        tick_size: The smallest price increment the broker quotes.
        tick_value: The money value of one tick for one lot.
        contract_size: Units of the instrument per lot.
        volume_min: The smallest order the broker accepts.
        volume_max: The largest.
        volume_step: The increment orders must be a multiple of. The single most
            common cause of a rejected order that looked perfectly reasonable.
        stops_level: The minimum distance, in points, a stop or limit must sit
            from the market. Transported and recorded; never used here to adjust
            a caller's stop, because adjusting it would be inventing one.
        trade_allowed: Whether the broker permits trading in it right now.
        spread: The current spread in points, if reported. A reading at a moment,
            not a property of the symbol.
        extra: Everything else the terminal reported, kept rather than dropped.

    Raises:
        MT5SpecError: If the symbol is blank or the extra fields are not a
            mapping.

    Example:
        >>> info = SymbolInfo(symbol="EURUSD", digits=5, volume_min=0.01, volume_step=0.01)
        >>> info.is_available
        False
        >>> info.symbol
        'EURUSD'
    """

    symbol: str
    availability: MT5SymbolAvailability = MT5SymbolAvailability.UNKNOWN
    description: str = ""
    base_currency: str = ""
    profit_currency: str = ""
    margin_currency: str = ""
    digits: int | None = None
    point: float | None = None
    tick_size: float | None = None
    tick_value: float | None = None
    contract_size: float | None = None
    volume_min: float | None = None
    volume_max: float | None = None
    volume_step: float | None = None
    stops_level: int | None = None
    trade_allowed: bool | None = None
    spread: int | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the symbol and sort the extra mapping.

        Raises:
            MT5SpecError: If the symbol is blank, or the extra fields are not a
                mapping.
        """
        object.__setattr__(
            self, "symbol", require_text(self.symbol, field="symbol", subject="symbol info")
        )
        try:
            extra = dict(self.extra)
        except (TypeError, ValueError) as exc:
            message = "a symbol info's extra fields must be a mapping"
            raise MT5SpecError(message, context={"symbol": self.symbol}) from exc
        object.__setattr__(self, "extra", sorted_mapping(extra))

    @property
    def is_available(self) -> bool:
        """Return whether the symbol is known and selected.

        Returns:
            ``True`` only for ``AVAILABLE``. A symbol that is known but not
            selected is deliberately not available: data calls against it return
            nothing, and treating that nothing as a quiet market is the failure
            this distinction exists to prevent.
        """
        return self.availability is MT5SymbolAvailability.AVAILABLE

    @property
    def is_tradable(self) -> bool:
        """Return whether the broker reported trading as permitted.

        Returns:
            ``True`` when the symbol is available and the broker said trading is
            allowed. ``False`` when it said otherwise **or said nothing**: an
            unreported permission is not a granted one.
        """
        return self.is_available and self.trade_allowed is True

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this specification.

        Returns:
            The specification, schema-stamped. Unreported fields are ``null``
            rather than absent or zeroed, so a reader can tell "the broker did
            not say" from "the broker said zero".
        """
        return stamp(
            {
                "symbol": self.symbol,
                "availability": str(self.availability),
                "description": self.description,
                "base_currency": self.base_currency,
                "profit_currency": self.profit_currency,
                "margin_currency": self.margin_currency,
                "digits": self.digits,
                "point": self.point,
                "tick_size": self.tick_size,
                "tick_value": self.tick_value,
                "contract_size": self.contract_size,
                "volume_min": self.volume_min,
                "volume_max": self.volume_max,
                "volume_step": self.volume_step,
                "stops_level": self.stops_level,
                "trade_allowed": self.trade_allowed,
                "spread": self.spread,
                "extra": dict(self.extra),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> SymbolInfo:
        """Rebuild a specification from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The specification.

        Raises:
            MT5SpecError: If the schema version is unsupported, the availability
                is not one this build knows, or a field is malformed.
        """
        read_schema_version(payload, record="mt5 symbol info")
        return cls(
            symbol=field_str(payload, "symbol"),
            availability=_availability(field_str(payload, "availability")),
            description=field_str(payload, "description"),
            base_currency=field_str(payload, "base_currency"),
            profit_currency=field_str(payload, "profit_currency"),
            margin_currency=field_str(payload, "margin_currency"),
            digits=field_int(payload, "digits"),
            point=field_number(payload, "point"),
            tick_size=field_number(payload, "tick_size"),
            tick_value=field_number(payload, "tick_value"),
            contract_size=field_number(payload, "contract_size"),
            volume_min=field_number(payload, "volume_min"),
            volume_max=field_number(payload, "volume_max"),
            volume_step=field_number(payload, "volume_step"),
            stops_level=field_int(payload, "stops_level"),
            trade_allowed=(
                None
                if payload.get("trade_allowed") is None
                else field_bool(payload, "trade_allowed")
            ),
            spread=field_int(payload, "spread"),
            extra=field_mapping(payload, "extra"),
        )

    @classmethod
    def from_terminal(
        cls, payload: Mapping[str, Any], *, availability: MT5SymbolAvailability
    ) -> SymbolInfo:
        """Normalise a terminal's ``symbol_info`` payload into a specification.

        Args:
            payload: The terminal's fields, as the transport delivered them.
            availability: What the resolver established about the symbol. Passed
                in rather than inferred from the payload, because "the terminal
                returned a record" says nothing about Market Watch selection.

        Returns:
            The specification, with MetaTrader's own field names mapped onto this
            record's and everything unrecognised preserved in ``extra``.

        Raises:
            MT5SpecError: If the payload names no symbol.
        """
        consumed = {
            "name",
            "symbol",
            "description",
            "currency_base",
            "currency_profit",
            "currency_margin",
            "digits",
            "point",
            "trade_tick_size",
            "trade_tick_value",
            "trade_contract_size",
            "volume_min",
            "volume_max",
            "volume_step",
            "trade_stops_level",
            "spread",
            "trade_mode",
        }
        trade_mode = payload.get("trade_mode")
        return cls(
            symbol=field_str(payload, "name") or field_str(payload, "symbol"),
            availability=availability,
            description=field_str(payload, "description"),
            base_currency=field_str(payload, "currency_base"),
            profit_currency=field_str(payload, "currency_profit"),
            margin_currency=field_str(payload, "currency_margin"),
            digits=field_int(payload, "digits"),
            point=field_number(payload, "point"),
            tick_size=field_number(payload, "trade_tick_size"),
            tick_value=field_number(payload, "trade_tick_value"),
            contract_size=field_number(payload, "trade_contract_size"),
            volume_min=field_number(payload, "volume_min"),
            volume_max=field_number(payload, "volume_max"),
            volume_step=field_number(payload, "volume_step"),
            stops_level=field_int(payload, "trade_stops_level"),
            trade_allowed=None if trade_mode is None else bool(trade_mode),
            spread=field_int(payload, "spread"),
            extra={key: value for key, value in payload.items() if key not in consumed},
        )


class SymbolResolver:
    """Looks a symbol up on one connection, and says what it found.

    Args:
        connection: The session to ask. Held rather than global, so a resolver
            for one broker cannot answer about another's symbols.
        capabilities: What the terminal was declared able to do.
        aliases: Caller-supplied spellings - ``{"EURUSD": "EURUSD.r"}``. Applied
            **exactly**, and recorded on the result. There is no fuzzy matching
            and no suffix stripping: a resolver that guessed a spelling would
            eventually place an order on an instrument nobody named.

    Example:
        >>> from aqrp.mt5.replay import RecordedTransport
        >>> from aqrp.mt5.terminal import MT5ConnectionConfig
        >>> from aqrp.mt5.connection import MT5Connection
        >>> transport = RecordedTransport()
        >>> connection = MT5Connection(
        ...     config=MT5ConnectionConfig(label="demo"), transport=transport
        ... )
        >>> resolver = SymbolResolver(connection=connection, aliases={"EURUSD": "EURUSD.r"})
        >>> resolver.spelling_for("EURUSD")
        'EURUSD.r'
        >>> resolver.spelling_for("GBPUSD")
        'GBPUSD'
    """

    def __init__(
        self,
        *,
        connection: MT5Connection,
        capabilities: MT5Capabilities | None = None,
        aliases: Mapping[str, str] | None = None,
    ) -> None:
        """Construct a resolver bound to one connection.

        Args:
            connection: The session to ask.
            capabilities: The declared capability set; the connection's when
                omitted.
            aliases: Caller-supplied exact spellings.
        """
        self._connection = connection
        self._capabilities = capabilities if capabilities is not None else connection.capabilities
        self._aliases = {
            str(key).strip(): str(value).strip() for key, value in (aliases or {}).items()
        }

    @property
    def aliases(self) -> Mapping[str, str]:
        """Return the caller-supplied spellings, as a read-only view."""
        return dict(self._aliases)

    def spelling_for(self, symbol: str) -> str:
        """Return the broker's spelling for a caller's name.

        Args:
            symbol: The caller's name for the instrument.

        Returns:
            The aliased spelling when the caller declared one, otherwise the name
            unchanged. Never a guess.

        Raises:
            MT5SpecError: If the name is blank.
        """
        name = require_text(symbol, field="symbol", subject="a symbol lookup")
        return self._aliases.get(name, name)

    def resolve(self, symbol: str) -> SymbolInfo:
        """Look a symbol up and return what the broker says about it.

        Args:
            symbol: The caller's name for the instrument.

        Returns:
            The specification, carrying an availability that distinguishes
            *unknown* from *known but not selected* from *known and trade
            disabled*. A caller who cannot proceed without a usable symbol
            checks :attr:`SymbolInfo.is_available` or calls :meth:`require`.

        Raises:
            MT5CapabilityError: If the adapter does not declare
                :data:`~aqrp.mt5.enums.MT5Capability.SYMBOL_INFO`.
            MT5ConnectionError: If the connection is not open.
        """
        self._capabilities.require(MT5Capability.SYMBOL_INFO, operation="resolve a symbol")
        spelling = self.spelling_for(symbol)
        response = self._connection.send(MT5Operation.SYMBOL_INFO, {"symbol": spelling})
        if not response.is_ok:
            return SymbolInfo(symbol=spelling, availability=MT5SymbolAvailability.UNKNOWN)
        return SymbolInfo.from_terminal(
            response.payload, availability=_availability_from_payload(response.payload)
        )

    def require(self, symbol: str) -> SymbolInfo:
        """Look a symbol up and refuse to continue unless it is usable.

        Args:
            symbol: The caller's name for the instrument.

        Returns:
            The specification, guaranteed ``AVAILABLE``.

        Raises:
            MT5SymbolError: If the symbol is unknown, unselected or trade
                disabled. The message names which, because the three have three
                different remedies and an undifferentiated "symbol error" sends
                somebody looking in the wrong place.
        """
        info = self.resolve(symbol)
        if info.is_available:
            return info
        message = "the broker cannot supply this symbol"
        raise MT5SymbolError(
            message,
            context={
                "requested": symbol,
                "spelling": info.symbol,
                "availability": str(info.availability),
                "alias_declared": symbol in self._aliases,
            },
        )

    def select(self, symbol: str, *, enable: bool = True) -> bool:
        """Put a symbol into Market Watch, or take it out.

        An action on terminal state, and therefore a method somebody calls on
        purpose. No fetch in this package selects a symbol on its own: a terminal
        a human is watching should not gain rows because a library ran.

        Args:
            symbol: The caller's name for the instrument.
            enable: ``True`` to select, ``False`` to deselect.

        Returns:
            Whether the terminal reported success.

        Raises:
            MT5CapabilityError: If the adapter does not declare
                :data:`~aqrp.mt5.enums.MT5Capability.SYMBOL_SELECTION`.
            MT5ConnectionError: If the connection is not open.
        """
        self._capabilities.require(
            MT5Capability.SYMBOL_SELECTION, operation="select a symbol into Market Watch"
        )
        spelling = self.spelling_for(symbol)
        response = self._connection.send(
            MT5Operation.SYMBOL_SELECT, {"symbol": spelling, "enable": enable}
        )
        return response.is_ok and bool(response.payload.get("selected", False))

    def list_symbols(self) -> Sequence[str]:
        """Return every symbol the terminal offers, in the order it listed them.

        Returns:
            The broker's own spellings. Not sorted and not filtered: the order a
            terminal lists symbols in is a fact about the terminal, and a caller
            comparing two listings wants to see it.

        Raises:
            MT5CapabilityError: If the adapter does not declare
                :data:`~aqrp.mt5.enums.MT5Capability.SYMBOL_LISTING`.
            MT5ConnectionError: If the connection is not open.
        """
        self._capabilities.require(
            MT5Capability.SYMBOL_LISTING, operation="list the broker's symbols"
        )
        response = self._connection.send(MT5Operation.SYMBOL_LIST, {})
        if not response.is_ok:
            return ()
        raw = response.payload.get("symbols", [])
        if not isinstance(raw, list):
            return ()
        return tuple(str(entry) for entry in raw)


def _availability(text: str) -> MT5SymbolAvailability:
    """Parse a stored availability, refusing one this build does not know.

    Args:
        text: The stored value.

    Returns:
        The availability.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5SymbolAvailability(text)
    except ValueError as exc:
        message = "a stored symbol availability is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc


def _availability_from_payload(payload: Mapping[str, Any]) -> MT5SymbolAvailability:
    """Classify what a terminal's ``symbol_info`` payload says about availability.

    Args:
        payload: The terminal's fields.

    Returns:
        ``AVAILABLE`` when the terminal reports the symbol visible in Market
        Watch and trading permitted, ``NOT_SELECTED`` when it is known but not
        visible, ``TRADE_DISABLED`` when it is visible but trading is off, and
        ``UNKNOWN`` when the payload names no symbol at all. The three failures
        stay apart because their remedies do.
    """
    if not (field_str(payload, "name") or field_str(payload, "symbol")):
        return MT5SymbolAvailability.UNKNOWN
    visible = payload.get("visible")
    if visible is not None and not bool(visible):
        return MT5SymbolAvailability.NOT_SELECTED
    trade_mode = payload.get("trade_mode")
    if trade_mode is not None and not bool(trade_mode):
        return MT5SymbolAvailability.TRADE_DISABLED
    return MT5SymbolAvailability.AVAILABLE
