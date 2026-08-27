"""The closed vocabularies of the MT5 connectivity layer.

Every one of these is a ``StrEnum``, so a serialised record reads as text and a
stored document does not depend on an integer whose meaning lives in this file.

**Why so many, and why each is closed.** The failure this module exists to
prevent is a value that means two things at once. "0" from a MetaTrader terminal
is a margin level of nothing and a margin level that is undefined; a trade that
"returned" is one that filled, one that was rejected, and one whose outcome
nobody knows. Every ambiguity below is split into named members precisely so that
the union is never representable.

**Nothing here is a broker constant.** MetaTrader's own integers - ``TRADE_RETCODE_DONE``
and its siblings - are *preserved verbatim* on the records that carry them (see
:class:`~aqrp.mt5.transport.MT5ErrorRecord` and
:class:`~aqrp.mt5.trading.ExecutionReceipt`). These vocabularies sit alongside
them and never replace them: a retcode this build has never seen must still be
storable, so the platform's own classification is a separate field from the
broker's number.
"""

from __future__ import annotations

import enum

__all__ = [
    "MT5Capability",
    "MT5ConnectionState",
    "MT5DataOrigin",
    "MT5DealDirection",
    "MT5FillPolicy",
    "MT5Operation",
    "MT5OrderKind",
    "MT5PositionDirection",
    "MT5RangeCoverage",
    "MT5RejectionKind",
    "MT5ResponseStatus",
    "MT5SeriesDefect",
    "MT5SymbolAvailability",
    "MT5TimeSourceKind",
    "MT5TradeAction",
    "MT5TradeOutcome",
    "ValueStatus",
]


class MT5ConnectionState(enum.StrEnum):
    """Where a connection is in its lifecycle.

    A closed set with no implicit transitions. ``CLOSED`` and ``FAILED`` are
    distinct terminal states because "the caller finished" and "the terminal went
    away" call for different operator responses, and a single ``INACTIVE`` would
    make them indistinguishable in a log written a week ago.
    """

    #: Constructed, never opened. The state at ``__init__``; guarantee 1.
    DISCONNECTED = "disconnected"
    #: ``open()`` is in flight. Requests are refused in this state.
    CONNECTING = "connecting"
    #: Initialised, logged in where a login was configured, requests permitted.
    CONNECTED = "connected"
    #: ``close()`` is in flight.
    CLOSING = "closing"
    #: Closed by the caller. Terminal; a connection is never reopened in place.
    CLOSED = "closed"
    #: The terminal refused, or went away. Terminal, and carries a reason.
    FAILED = "failed"


class MT5Capability(enum.StrEnum):
    """One thing a particular terminal, broker and transport can actually do.

    Guarantee 18: the adapter declares its capabilities rather than assuming
    every terminal supports every feature. Brokers genuinely differ - many
    feeds carry no real volume, some carry no tick history at all, and
    ``CLOSE_ALL`` is a convenience some transports do not implement.
    """

    #: Historical OHLC bars for a symbol, timeframe and range.
    HISTORICAL_BARS = "historical_bars"
    #: Historical ticks. Absent on a great many retail feeds.
    HISTORICAL_TICKS = "historical_ticks"
    #: The latest tick for a symbol.
    LIVE_TICK = "live_tick"
    #: Contract specifications for a symbol.
    SYMBOL_INFO = "symbol_info"
    #: Enumerating the symbols the terminal offers.
    SYMBOL_LISTING = "symbol_listing"
    #: Selecting a symbol into Market Watch.
    SYMBOL_SELECTION = "symbol_selection"
    #: Account balance, equity and margin.
    ACCOUNT_INFO = "account_info"
    #: Open positions.
    POSITIONS = "positions"
    #: Working orders.
    ORDERS = "orders"
    #: Deal history.
    DEALS = "deals"
    #: The terminal's own server time.
    SERVER_TIME = "server_time"
    #: Real (exchange) volume on bars. Absent on most retail forex feeds.
    REAL_VOLUME = "real_volume"
    #: A dry-run margin and validity check before sending an order.
    ORDER_CHECK = "order_check"
    #: Opening a position or placing an order.
    TRADE_OPEN = "trade_open"
    #: Modifying an existing order or position.
    TRADE_MODIFY = "trade_modify"
    #: Closing one position.
    TRADE_CLOSE = "trade_close"
    #: Closing every position, as a single transport operation.
    TRADE_CLOSE_ALL = "trade_close_all"
    #: A caller-supplied token the terminal carries through to the result, so a
    #: duplicate submission is detectable. Guarantee 17.
    IDEMPOTENCY_TOKEN = "idempotency_token"  # noqa: S105 - a capability name, not a credential


class MT5Operation(enum.StrEnum):
    """The transport operations this layer knows how to name.

    Every external call is one of these. The set is closed so that a request
    fingerprint is a fingerprint of something nameable, and so that an adapter
    cannot grow a private side channel that no capability governs.
    """

    PING = "ping"
    TERMINAL_INFO = "terminal_info"
    SERVER_TIME = "server_time"
    SYMBOL_LIST = "symbol_list"
    SYMBOL_INFO = "symbol_info"
    SYMBOL_SELECT = "symbol_select"
    COPY_RATES = "copy_rates"
    COPY_TICKS = "copy_ticks"
    LAST_TICK = "last_tick"
    ACCOUNT_INFO = "account_info"
    POSITIONS = "positions"
    ORDERS = "orders"
    DEALS = "deals"
    ORDER_CHECK = "order_check"
    ORDER_SEND = "order_send"


class MT5ResponseStatus(enum.StrEnum):
    """How a transport round trip ended.

    ``TIMEOUT`` and ``UNAVAILABLE`` are separate members and neither is ``ERROR``,
    because guarantee 16 turns on the difference: a broker that answered "no" and
    a deadline that expired with nothing heard are not the same event, and only
    one of them tells you whether an order exists.
    """

    #: The terminal answered and the payload is readable.
    OK = "ok"
    #: The terminal answered with a failure - a retcode, a ``last_error``.
    ERROR = "error"
    #: The deadline expired. The outcome is *unknown*, not failed.
    TIMEOUT = "timeout"
    #: No terminal was reachable at all.
    UNAVAILABLE = "unavailable"
    #: The terminal answered with something this layer cannot read.
    MALFORMED = "malformed"


class ValueStatus(enum.StrEnum):
    """Whether a reading exists, and if not, why not.

    The same discipline Module 029 applies to a metric, for the same reason: a
    balance that could not be read and renders as ``0.00`` does not merely lose
    information, it reassures. There is no default here and no ``or 0``.
    """

    #: Read from the terminal, and the number is present.
    OBSERVED = "observed"
    #: The terminal could not supply it. A fault to investigate.
    UNAVAILABLE = "unavailable"
    #: Meaningless in this context - a margin level with no margin in use.
    UNDEFINED = "undefined"
    #: The caller chose not to read it.
    NOT_REQUESTED = "not_requested"


class MT5DataOrigin(enum.StrEnum):
    """Where a batch of market data actually came from.

    Recorded on every response, because "the same bars" from two origins are not
    the same evidence. A bar assembled from a live poll has a different
    revision history from one read out of the terminal's stored history, and a
    study that mixes them without saying so cannot be replicated.
    """

    #: The terminal's stored history, addressed by a time range.
    HISTORICAL_BARS = "historical_bars"
    #: The terminal's stored history, addressed by position and count.
    HISTORICAL_BARS_BY_POSITION = "historical_bars_by_position"
    #: Stored tick history.
    HISTORICAL_TICKS = "historical_ticks"
    #: A repeated read of the current bar or quote.
    LIVE_POLL = "live_poll"
    #: The single latest tick.
    LAST_TICK = "last_tick"
    #: Supplied by the caller - a replayed capture, a fixture. Declared, never
    #: inferred, so that recorded data is never mistaken for a live read.
    CALLER_SUPPLIED = "caller_supplied"


class MT5TimeSourceKind(enum.StrEnum):
    """What the broker's raw time value actually was, before anything read it.

    MetaTrader hands out integers. What those integers *mean* - seconds or
    milliseconds, and in whose clock - is a property of the terminal and the
    call, and getting it wrong shifts an entire history by hours without
    producing a single malformed record.
    """

    #: Whole seconds since the Unix epoch, in the broker's server clock.
    EPOCH_SECONDS = "epoch_seconds"
    #: Milliseconds since the Unix epoch, in the broker's server clock.
    EPOCH_MILLISECONDS = "epoch_milliseconds"
    #: An already-resolved instant supplied with its own offset.
    RESOLVED_INSTANT = "resolved_instant"


class MT5RangeCoverage(enum.StrEnum):
    """How the returned range relates to the requested one.

    A separate field rather than an inference, because the distinction between
    "the broker has no more history" and "the broker truncated the answer" is
    invisible in the bars themselves and decides whether a short sample is a fact
    about the market or an artefact of the request.
    """

    #: Returned range covers the requested range.
    COMPLETE = "complete"
    #: Something came back, but less than was asked for.
    PARTIAL = "partial"
    #: The request was well-formed and the broker held nothing for it.
    EMPTY = "empty"
    #: Nothing came back because the request failed. Never confused with EMPTY:
    #: a holiday and a dropped connection produce the same zero bars.
    NOT_RETURNED = "not_returned"


class MT5SeriesDefect(enum.StrEnum):
    """A defect observed in a returned series. Reported, never repaired.

    Detection is this layer's job because it is the only layer that saw the raw
    delivery. Repair is nobody's job here: filling a gap, dropping a duplicate
    or sorting a series are three decisions, and each belongs to a caller who
    can be asked why they made it.
    """

    #: Two bars or ticks share a timestamp.
    DUPLICATE_TIMESTAMP = "duplicate_timestamp"
    #: A timestamp is earlier than the one before it.
    OUT_OF_ORDER = "out_of_order"
    #: A whole number of periods is missing between two consecutive bars.
    MISSING_PERIOD = "missing_period"
    #: A timestamp is not on a boundary of the requested timeframe.
    UNALIGNED_TIMESTAMP = "unaligned_timestamp"
    #: The final bar's period had not closed when the data was taken. The single
    #: most common source of accidental look-ahead in a live-fed backtest.
    UNCLOSED_FINAL_PERIOD = "unclosed_final_period"
    #: A bar lies outside the requested range.
    OUTSIDE_REQUESTED_RANGE = "outside_requested_range"


class MT5SymbolAvailability(enum.StrEnum):
    """What a resolver found when it looked a symbol up."""

    #: Known to the broker and selected in Market Watch.
    AVAILABLE = "available"
    #: Known to the broker, not currently selected. Data calls may return
    #: nothing until it is selected, which is a different fault from absence.
    NOT_SELECTED = "not_selected"
    #: The broker does not have this symbol under this spelling.
    UNKNOWN = "unknown"
    #: Known, but the broker permits no trading in it right now.
    TRADE_DISABLED = "trade_disabled"


class MT5TradeAction(enum.StrEnum):
    """What a caller asked the terminal to do.

    Four members, and every one of them is transport. Module 030 executes only
    caller-supplied requests; nothing in this vocabulary decides *what* to trade,
    and there is deliberately no member for closing "the losing ones" or for
    anything else that would require this layer to have an opinion.
    """

    OPEN = "open"
    MODIFY = "modify"
    CLOSE = "close"
    CLOSE_ALL = "close_all"


class MT5OrderKind(enum.StrEnum):
    """The order type, in MetaTrader's own taxonomy.

    Named rather than numbered so a stored request is readable, and mapped to the
    terminal's integers at the transport edge only.
    """

    BUY = "buy"
    SELL = "sell"
    BUY_LIMIT = "buy_limit"
    SELL_LIMIT = "sell_limit"
    BUY_STOP = "buy_stop"
    SELL_STOP = "sell_stop"
    BUY_STOP_LIMIT = "buy_stop_limit"
    SELL_STOP_LIMIT = "sell_stop_limit"


class MT5FillPolicy(enum.StrEnum):
    """What the broker should do with a volume it cannot fill entirely.

    Transported exactly as the caller supplied it. This layer never chooses a
    fill policy, because the choice between "give me what you have" and "give me
    all of it or nothing" changes what a strategy actually did.
    """

    #: Fill or kill: all of it, or none.
    FILL_OR_KILL = "fill_or_kill"
    #: Immediate or cancel: whatever is available now, remainder cancelled.
    IMMEDIATE_OR_CANCEL = "immediate_or_cancel"
    #: Return: whatever is available now, remainder left working.
    RETURN = "return"


class MT5TradeOutcome(enum.StrEnum):
    """How a trade request ended, as this platform classifies it.

    The broker's retcode is preserved verbatim beside this; the two are separate
    fields because a retcode this build has never seen must still be storable and
    must still be classified honestly - as ``UNKNOWN``, which is what it is.

    ``PARTIALLY_FILLED`` is its own member (guarantee 13) and ``UNKNOWN`` is its
    own member (guarantee 16). Neither may ever collapse into ``FILLED``.
    """

    #: The requested volume was executed in full.
    FILLED = "filled"
    #: Some of the requested volume was executed. Explicit, always.
    PARTIALLY_FILLED = "partially_filled"
    #: The order was accepted and is working; nothing has executed yet.
    PLACED = "placed"
    #: An existing order or position was changed.
    MODIFIED = "modified"
    #: The broker refused. Never a success. Guarantee 10.
    REJECTED = "rejected"
    #: The request was cancelled before executing.
    CANCELLED = "cancelled"
    #: The deadline expired, or the connection dropped mid-flight. The order may
    #: or may not exist at the broker, and this layer will not guess.
    UNKNOWN = "unknown"


class MT5RejectionKind(enum.StrEnum):
    """Why the broker refused, as this platform classifies it.

    A classification laid *alongside* the broker's own retcode and message, never
    in place of them. ``OTHER`` exists so an unfamiliar retcode is recorded
    honestly rather than forced into the nearest familiar bucket.
    """

    #: Price moved; requote or "off quotes".
    PRICE_CHANGED = "price_changed"
    #: The requested volume is outside the symbol's permitted range or step.
    INVALID_VOLUME = "invalid_volume"
    #: The stop or limit price is invalid or too close to the market.
    INVALID_STOPS = "invalid_stops"
    #: Not enough free margin.
    INSUFFICIENT_FUNDS = "insufficient_funds"
    #: The market is closed, or trading in this symbol is disabled.
    MARKET_CLOSED = "market_closed"
    #: Trading is disabled for the account or in the terminal.
    TRADE_DISABLED = "trade_disabled"
    #: The broker's own limit on positions or orders was reached.
    LIMIT_REACHED = "limit_reached"
    #: The request itself was malformed.
    INVALID_REQUEST = "invalid_request"
    #: The connection to the trade server failed.
    CONNECTION = "connection"
    #: A retcode outside this vocabulary. Recorded as itself.
    OTHER = "other"


class MT5PositionDirection(enum.StrEnum):
    """Which way a position is held."""

    LONG = "long"
    SHORT = "short"


class MT5DealDirection(enum.StrEnum):
    """What a deal did to a position.

    ``IN``, ``OUT`` and ``IN_OUT`` are MetaTrader's own entry classifications; a
    reversal is genuinely one deal that closes and opens, and flattening it into
    two would invent a deal identifier the broker never issued.
    """

    #: Entry into the market.
    IN = "in"
    #: Exit from the market.
    OUT = "out"
    #: A reversal: closes one direction and opens the other.
    IN_OUT = "in_out"
    #: A close-by, or a broker-side adjustment.
    OTHER = "other"
