"""The transport that actually drives a MetaTrader 5 terminal.

The only file in AQRP that touches the ``MetaTrader5`` package, and it touches it
through :func:`~aqrp.mt5.runtime.load_metatrader5` at send time. Everything else
in the platform - including everything else in this package - speaks to
:class:`~aqrp.mt5.transport.MT5Transport` and does not know a terminal exists.

**It answers; it does not raise.** Every broker failure comes back as an
:class:`~aqrp.mt5.transport.MT5Response` with a non-``OK`` status and an
:class:`~aqrp.mt5.transport.MT5ErrorRecord` carrying ``last_error()`` verbatim. A
raise would unwind past the place the record gets written, and the record is the
point. The two exceptions this class does raise are both about *this side* being
unable to function: no ``MetaTrader5`` package, or an operation nobody
implemented.

**``None`` is a failure, not an empty answer.** The ``MetaTrader5`` package
returns ``None`` from ``copy_rates_range`` when the call fails, and an empty
array when the broker genuinely has nothing. Those are different facts and this
transport keeps them apart: ``None`` becomes ``ERROR`` with ``last_error()`` on
the record, and an empty array becomes ``OK`` with zero rows. Collapsing them is
the single most common way a MetaTrader integration turns a dropped connection
into a quiet market.

**Nothing is retried and nothing is cached.** One request in, one call out, one
answer back.

**Untested against a live broker in this build.** Module 030 shipped as a
build-only phase; this class was verified by construction, by its refusal path
with no package installed, and by review. It has not been exercised against a
running terminal here, and ``docs/MT5.md`` says so under known limitations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.mt5.enums import MT5Operation, MT5ResponseStatus
from aqrp.mt5.errors import MT5CapabilityError
from aqrp.mt5.runtime import load_metatrader5
from aqrp.mt5.transport import MT5ErrorRecord, MT5Response

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.mt5.terminal import MT5ConnectionConfig
    from aqrp.mt5.transport import MT5Request

__all__ = ["MetaTrader5Transport"]

#: MetaTrader's own timeframe constants, by this platform's canonical timeframe
#: text. A lookup rather than arithmetic: the terminal's integers are not a
#: formula (``MN1`` is 49153, not a multiple of anything), and a computed value
#: would be silently wrong for the monthly bar.
_LAST_ERROR_FIELDS: Final[int] = 2

#: MetaTrader's own timeframe constants, by canonical timeframe text.
_TIMEFRAME_ATTRIBUTES: Final[dict[str, str]] = {
    "1m": "TIMEFRAME_M1",
    "2m": "TIMEFRAME_M2",
    "3m": "TIMEFRAME_M3",
    "4m": "TIMEFRAME_M4",
    "5m": "TIMEFRAME_M5",
    "6m": "TIMEFRAME_M6",
    "10m": "TIMEFRAME_M10",
    "12m": "TIMEFRAME_M12",
    "15m": "TIMEFRAME_M15",
    "20m": "TIMEFRAME_M20",
    "30m": "TIMEFRAME_M30",
    "1h": "TIMEFRAME_H1",
    "2h": "TIMEFRAME_H2",
    "3h": "TIMEFRAME_H3",
    "4h": "TIMEFRAME_H4",
    "6h": "TIMEFRAME_H6",
    "8h": "TIMEFRAME_H8",
    "12h": "TIMEFRAME_H12",
    "1d": "TIMEFRAME_D1",
    "1w": "TIMEFRAME_W1",
    "1mo": "TIMEFRAME_MN1",
}


class MetaTrader5Transport:
    """Drives a real terminal through the ``MetaTrader5`` package.

    Args:
        config: The session declaration - which terminal, which login, which
            server, what deadline. Held so that ``initialize`` is called with the
            caller's declaration and nothing discovered.
        label: The caller's name for this transport, stamped on every response.

    Note:
        Constructing this is safe on any machine. It imports nothing and starts
        nothing; the ``MetaTrader5`` package is resolved on the first
        :meth:`send`. That is guarantee 1: a platform that constructs its
        adapters at start-up must not thereby start a terminal.

    Example:
        >>> from aqrp.mt5.terminal import MT5ConnectionConfig
        >>> transport = MetaTrader5Transport(config=MT5ConnectionConfig(label="live"))
        >>> transport.label
        'metatrader5'
    """

    def __init__(self, *, config: MT5ConnectionConfig, label: str = "metatrader5") -> None:
        """Construct a terminal transport, importing and starting nothing.

        Args:
            config: The session declaration.
            label: The caller's name for this transport.
        """
        self._config = config
        self._label = label.strip() or "metatrader5"
        self._initialised = False

    @property
    def label(self) -> str:
        """Return the caller's name for this transport."""
        return self._label

    def send(self, request: MT5Request) -> MT5Response:
        """Perform one operation against the terminal.

        Args:
            request: The operation and its canonical parameters.

        Returns:
            The answer. A broker failure is a non-``OK`` response carrying
            ``last_error()`` verbatim, never an exception - so the retcode and
            the message survive into whatever record the caller writes.

        Raises:
            MT5PackageUnavailableError: If the ``MetaTrader5`` package is not
                installed. A fact about the machine, not about the broker.
            MT5CapabilityError: If the operation is one this transport does not
                implement.
        """
        terminal = load_metatrader5()
        handler = _HANDLERS.get(request.operation)
        if handler is None:
            message = "this MT5 transport does not implement the requested operation"
            raise MT5CapabilityError(
                message,
                context={
                    "operation": str(request.operation),
                    "implemented": sorted(str(name) for name in _HANDLERS),
                },
            )
        if not self._initialised and not self._initialise(terminal):
            return self._failure(request, terminal, source="initialize")
        payload = handler(terminal, request.parameters)
        if payload is None:
            return self._failure(request, terminal, source="last_error")
        return MT5Response(
            request_id=request.request_id,
            connection_id=request.context.connection_id,
            status=MT5ResponseStatus.OK,
            payload=payload,
            transport_label=self._label,
        )

    def shutdown(self) -> None:
        """Release the terminal, if this transport started it.

        Idempotent. Called by whoever owns the connection; not called from a
        destructor or an ``atexit`` hook, because a process-global released at an
        arbitrary moment is exactly the hidden lifecycle this package refuses to
        have.
        """
        if not self._initialised:
            return
        terminal = load_metatrader5()
        terminal.shutdown()
        self._initialised = False

    def _initialise(self, terminal: Any) -> bool:
        """Start or attach to the terminal, using only the declared config.

        Args:
            terminal: The ``MetaTrader5`` module.

        Returns:
            Whether the terminal accepted. Nothing is searched for and nothing is
            defaulted beyond what MetaTrader itself defaults: the path is the
            caller's, the login is the caller's, and an absent login means the
            caller wants whatever session the terminal already holds.
        """
        arguments: dict[str, Any] = {"timeout": int(self._config.timeout_seconds * 1000)}
        if self._config.login is not None:
            arguments["login"] = self._config.login
            if not self._config.password.is_empty:
                arguments["password"] = self._config.password.reveal()
            if self._config.server:
                arguments["server"] = self._config.server
        if self._config.portable:
            arguments["portable"] = True
        started = (
            terminal.initialize(self._config.terminal_path, **arguments)
            if self._config.terminal_path
            else terminal.initialize(**arguments)
        )
        self._initialised = bool(started)
        return self._initialised

    def _failure(self, request: MT5Request, terminal: Any, *, source: str) -> MT5Response:
        """Build the response for a call the terminal did not satisfy.

        Args:
            request: What was sent.
            terminal: The ``MetaTrader5`` module.
            source: Which vocabulary the code belongs to.

        Returns:
            An ``ERROR`` response carrying the terminal's own code and message,
            unmodified. The credential never reaches this record: the config's
            password is a :class:`~aqrp.mt5.terminal.Secret` and nothing here
            reveals it.
        """
        code, message = _last_error(terminal)
        return MT5Response(
            request_id=request.request_id,
            connection_id=request.context.connection_id,
            status=MT5ResponseStatus.ERROR,
            error=MT5ErrorRecord(
                code=code,
                message=message,
                source=source,
                detail={"operation": str(request.operation)},
            ),
            transport_label=self._label,
        )


def _last_error(terminal: Any) -> tuple[int | None, str]:
    """Read the terminal's own last error, defensively.

    Args:
        terminal: The ``MetaTrader5`` module.

    Returns:
        The code and message. Both are the terminal's; when it reports nothing
        usable the message says so rather than inventing a plausible one.
    """
    reported = terminal.last_error()
    if isinstance(reported, (tuple, list)) and len(reported) >= _LAST_ERROR_FIELDS:
        code = reported[0] if isinstance(reported[0], int) else None
        return code, str(reported[1])
    return None, "the terminal reported no error detail"


def _records(rows: Any) -> list[dict[str, Any]] | None:
    """Convert a terminal's array or tuple of records into plain mappings.

    Args:
        rows: What the ``MetaTrader5`` call returned.

    Returns:
        The records, or ``None`` when the call failed. **``None`` is preserved**:
        the package returns ``None`` for a failed call and an empty sequence for
        a genuinely empty answer, and this function keeps those apart so the
        caller can too.
    """
    if rows is None:
        return None
    converted: list[dict[str, Any]] = []
    for row in rows:
        as_dict = getattr(row, "_asdict", None)
        if callable(as_dict):
            converted.append({str(key): value for key, value in as_dict().items()})
        elif hasattr(row, "dtype") and getattr(row.dtype, "names", None):
            converted.append({str(name): row[name].item() for name in row.dtype.names})
        else:
            converted.append({str(key): value for key, value in dict(row).items()})
    return converted


def _record(row: Any) -> dict[str, Any] | None:
    """Convert one terminal record into a plain mapping.

    Args:
        row: What the ``MetaTrader5`` call returned.

    Returns:
        The record, or ``None`` when the call failed.
    """
    if row is None:
        return None
    as_dict = getattr(row, "_asdict", None)
    if callable(as_dict):
        return {str(key): value for key, value in as_dict().items()}
    return {str(key): value for key, value in dict(row).items()}


def _timeframe_constant(terminal: Any, text: str) -> Any:
    """Return MetaTrader's own constant for a canonical timeframe.

    Args:
        terminal: The ``MetaTrader5`` module.
        text: The canonical timeframe text.

    Returns:
        The terminal's constant.

    Raises:
        MT5CapabilityError: If MetaTrader has no timeframe for it. Refused rather
            than rounded to the nearest one: a study run at H1 because H3 was
            unavailable is a different study, and nothing in the data would say
            so.
    """
    attribute = _TIMEFRAME_ATTRIBUTES.get(text)
    constant = None if attribute is None else getattr(terminal, attribute, None)
    if constant is None:
        message = "MetaTrader has no timeframe matching this request"
        raise MT5CapabilityError(
            message,
            context={"timeframe": text, "supported": sorted(_TIMEFRAME_ATTRIBUTES)},
        )
    return constant


def _parse_instant(text: str) -> Any:
    """Parse an ISO-8601 parameter back into a datetime for the terminal.

    Args:
        text: The ISO-8601 text a request carried.

    Returns:
        The instant, with whatever offset the text declared. Not converted to
        UTC: the terminal is handed the instant the caller wrote, and any
        reinterpretation is the caller's declared one.
    """
    from datetime import datetime  # noqa: PLC0415

    return datetime.fromisoformat(text)


def _terminal_info(terminal: Any, _parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read what the terminal says about itself."""
    return _record(terminal.terminal_info())


def _account_info(terminal: Any, _parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read the account record."""
    return _record(terminal.account_info())


def _symbol_info(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read one symbol's contract specification."""
    return _record(terminal.symbol_info(str(parameters["symbol"])))


def _symbol_select(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Select a symbol into Market Watch, or take it out."""
    selected = terminal.symbol_select(
        str(parameters["symbol"]), bool(parameters.get("enable", True))
    )
    return None if selected is None else {"selected": bool(selected)}


def _symbol_list(terminal: Any, _parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """List every symbol the terminal offers, in the order it listed them."""
    symbols = terminal.symbols_get()
    if symbols is None:
        return None
    return {"symbols": [str(getattr(item, "name", item)) for item in symbols]}


def _last_tick_call(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read the latest tick for one symbol."""
    return _record(terminal.symbol_info_tick(str(parameters["symbol"])))


def _copy_rates(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Copy bars for a window, or for a count, exactly as asked."""
    symbol = str(parameters["symbol"])
    timeframe = _timeframe_constant(terminal, str(parameters.get("timeframe", "")))
    start = parameters.get("start")
    end = parameters.get("end")
    if start is not None and end is not None:
        rows = terminal.copy_rates_range(
            symbol, timeframe, _parse_instant(str(start)), _parse_instant(str(end))
        )
    elif start is not None:
        rows = terminal.copy_rates_from(
            symbol, timeframe, _parse_instant(str(start)), int(parameters.get("count", 0))
        )
    else:
        rows = terminal.copy_rates_from_pos(symbol, timeframe, 0, int(parameters.get("count", 0)))
    records = _records(rows)
    return None if records is None else {"rates": records}


def _copy_ticks(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Copy ticks for a window."""
    symbol = str(parameters["symbol"])
    start = parameters.get("start")
    end = parameters.get("end")
    if start is None or end is None:
        rows = terminal.copy_ticks_from(
            symbol,
            _parse_instant(str(start)) if start is not None else None,
            int(parameters.get("count", 0)),
            terminal.COPY_TICKS_ALL,
        )
    else:
        rows = terminal.copy_ticks_range(
            symbol,
            _parse_instant(str(start)),
            _parse_instant(str(end)),
            terminal.COPY_TICKS_ALL,
        )
    records = _records(rows)
    return None if records is None else {"ticks": records}


def _positions(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read open positions, optionally restricted to one symbol."""
    symbol = parameters.get("symbol")
    rows = (
        terminal.positions_get(symbol=str(symbol))
        if symbol is not None
        else terminal.positions_get()
    )
    records = _records(rows)
    return None if records is None else {"positions": records}


def _orders(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read working orders, optionally restricted to one symbol."""
    symbol = parameters.get("symbol")
    rows = terminal.orders_get(symbol=str(symbol)) if symbol is not None else terminal.orders_get()
    records = _records(rows)
    return None if records is None else {"orders": records}


def _deals(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read deal history for a window."""
    start = parameters.get("start")
    end = parameters.get("end")
    rows = terminal.history_deals_get(
        _parse_instant(str(start)) if start is not None else None,
        _parse_instant(str(end)) if end is not None else None,
    )
    records = _records(rows)
    return None if records is None else {"deals": records}


def _server_time(terminal: Any, _parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read the terminal's own view of the server clock.

    Returns:
        The terminal's ``time_server`` field where it exposes one. Not
        substituted with this machine's clock when it does not: a server time
        read from the local host is not a server time, and a caller comparing the
        two to establish an offset would compare a number with itself.
    """
    info = _record(terminal.terminal_info())
    if info is None:
        return None
    return {"time_server": info.get("time_server")}


def _ping(terminal: Any, _parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Confirm the terminal is answering at all."""
    info = _record(terminal.terminal_info())
    return None if info is None else {"connected": bool(info.get("connected", False))}


def _order_check(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Ask the broker to validate a request without sending it."""
    return _record(terminal.order_check(dict(parameters)))


def _order_send(terminal: Any, parameters: Mapping[str, Any]) -> dict[str, Any] | None:
    """Send exactly the request the caller built.

    The parameters reach the terminal as the caller assembled them. Nothing here
    adjusts a volume, moves a stop, chooses a fill policy or supplies a deviation
    the caller left out - the whole reason this transport is a thin dispatch is
    so that there is no room for any of that to happen.
    """
    return _record(terminal.order_send(dict(parameters)))


#: The dispatch table. Every operation this transport implements, and no path to
#: the terminal that is not in it - so a capability that was never declared has
#: no back door.
_HANDLERS: Final[dict[MT5Operation, Any]] = {
    MT5Operation.PING: _ping,
    MT5Operation.TERMINAL_INFO: _terminal_info,
    MT5Operation.SERVER_TIME: _server_time,
    MT5Operation.SYMBOL_LIST: _symbol_list,
    MT5Operation.SYMBOL_INFO: _symbol_info,
    MT5Operation.SYMBOL_SELECT: _symbol_select,
    MT5Operation.COPY_RATES: _copy_rates,
    MT5Operation.COPY_TICKS: _copy_ticks,
    MT5Operation.LAST_TICK: _last_tick_call,
    MT5Operation.ACCOUNT_INFO: _account_info,
    MT5Operation.POSITIONS: _positions,
    MT5Operation.ORDERS: _orders,
    MT5Operation.DEALS: _deals,
    MT5Operation.ORDER_CHECK: _order_check,
    MT5Operation.ORDER_SEND: _order_send,
}
