"""Typed failures the MT5 connectivity layer raises.

Eleven kinds, separated because the correct response to each differs - and
because the distinctions that matter most here are the ones a careless connector
loses.

**The MetaTrader 5 package is not installed.** :class:`MT5PackageUnavailableError`.
Its own type because it is an *environment* fact rather than a broker fact: the
core platform imports :mod:`aqrp.mt5` on a machine with no terminal and no
``MetaTrader5`` wheel, and must be able to tell that apart from a terminal that
refused a login.

**A record cannot be built.** :class:`MT5SpecError`, raised at construction: a
request with no symbol, a batch whose declared count disagrees with its bars,
metadata JSON cannot represent. Raised where the value is built rather than where
it is read, because a malformed request discovered later has already been
fingerprinted and possibly sent.

**The connection is not in a state that permits this.**
:class:`MT5ConnectionError`. A request issued before ``open()``, a second
``open()`` on a live connection, a login the terminal refused, a terminal that
went away mid-session. Its own type because the remedy is a lifecycle action, not
a retry of the same call.

**The connection identity does not match.** :class:`MT5IdentityMismatchError`.
A response echoing a different terminal, login or server than the one the request
declared. Guarantee 4 - *one connector instance must not silently control another
user's terminal* - is this exception. A platform running two connectors against
two brokers must fail loudly here rather than quietly attribute one account's
positions to the other.

**The symbol is not usable.** :class:`MT5SymbolError`. Unknown to the broker,
present but not selected in Market Watch, or disabled for trading. Kept apart
from :class:`MT5DataError` because the remedy is a configuration change - a
different broker spelling, a Market Watch selection - rather than a different
window of history.

**The data is absent, stale or self-contradictory.** :class:`MT5DataError`. A
historical request that returned nothing where the caller declared it required
something, a batch whose bars are not the bars it says it holds, a quote older
than the caller's declared staleness bound. Never repaired: this layer reports
and refuses, and it never fills.

**The request did not complete in time.** :class:`MT5TimeoutError`. Its own type
because of guarantee 16 - *a timeout cannot be interpreted as successful
execution*. A timeout on a trade request is the one failure whose honest answer
is "unknown", and code that catches a generic error and assumes the trade did not
happen is code that will eventually double a position.

**The terminal said something this layer cannot parse.**
:class:`MT5ProtocolError`. A ``None`` where a structure was promised, a record
missing a field, a payload that is not a mapping. Refused rather than coerced,
because a half-read trade result is the input to a fabricated receipt.

**A trade record contradicts itself.** :class:`MT5TradeError`. Distinct from a
broker *rejection*, which is not an exception at all.

**Something was asked of a terminal that cannot do it.**
:class:`MT5CapabilityError`. Guarantee 18 in exception form: the adapter declares
what it can do and refuses the rest, rather than assuming every terminal supports
every feature.

**Something asked this layer to decide.** :class:`ForbiddenCapabilityError`.
Raised by :mod:`aqrp.mt5.guard` when a public name in this package claims a
capability Module 030 must not have - sizing a trade, inventing a stop, choosing
what to buy. Module 030 transports; anything that decides belongs to a layer that
can be asked why it decided.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "ForbiddenCapabilityError",
    "MT5CapabilityError",
    "MT5ConnectionError",
    "MT5DataError",
    "MT5Error",
    "MT5IdentityMismatchError",
    "MT5PackageUnavailableError",
    "MT5ProtocolError",
    "MT5SpecError",
    "MT5SymbolError",
    "MT5TimeoutError",
    "MT5TradeError",
]


class MT5Error(PlatformError):
    """Base class for every failure originating in the MT5 connectivity layer.

    Note:
        This is the *exception*. The MetaTrader terminal's own failure - a
        retcode, a broker message, a rejection reason - is a **value**, carried
        by :class:`~aqrp.mt5.transport.MT5ErrorRecord` on an
        :class:`~aqrp.mt5.transport.MT5Response`. The two are deliberately
        different things: a broker rejection is information the platform must
        keep and fingerprint, not a traceback that unwinds past the record of
        what the broker said.
    """


class MT5PackageUnavailableError(MT5Error):
    """The ``MetaTrader5`` package is not importable on this machine.

    An environment fact, not a broker fact. :mod:`aqrp.mt5` imports cleanly
    without it - guarantee 1 - and only the transport that genuinely drives a
    terminal ever asks for it, at the moment it is asked to send something.
    """


class MT5SpecError(MT5Error):
    """An MT5 record cannot be built from what was supplied.

    A blank symbol, an inverted time range, a batch whose declared bar count
    disagrees with the bars it holds, metadata containing something JSON cannot
    represent. Raised at construction so that a malformed request never reaches
    a digest and never reaches a terminal.
    """


class MT5ConnectionError(MT5Error):
    """The connection is not in a state that permits what was asked.

    A request issued before ``open()`` or after ``close()``, a second ``open()``
    on a live connection, an initialise or login the terminal refused, or a
    terminal that went away mid-session. The remedy is a lifecycle action rather
    than a retry, which is why this is not folded into
    :class:`MT5ProtocolError`.
    """


class MT5IdentityMismatchError(MT5Error):
    """A response does not belong to the connection that asked for it.

    The terminal, login or server echoed back differs from the one the request
    declared, or the response's request identifier is not the one sent. This is
    guarantee 4 made enforceable: with two connectors open against two brokers,
    the failure mode that must never be silent is one account's state being
    attributed to the other.
    """


class MT5SymbolError(MT5Error):
    """A symbol is unknown, unselected or not tradable.

    Kept apart from :class:`MT5DataError` because the remedy differs: this is a
    configuration question - the broker's spelling, a Market Watch selection, a
    trading mode - rather than a question about a window of history.
    """


class MT5DataError(MT5Error):
    """Market data is absent, stale, or disagrees with its own description.

    Raised when a batch's declared range or count does not match its bars, when
    a caller declared data required and none came back, or when a quote is older
    than a declared staleness bound. Never repaired here: this layer reports the
    defect and refuses. Filling a gap is a decision, and it belongs to whoever
    can be asked why they filled it.
    """


class MT5TimeoutError(MT5Error):
    """A request did not complete within its declared deadline.

    Its own type on purpose. A timeout on a read is an inconvenience; a timeout
    on a trade request is the one failure whose honest answer is *unknown*, and
    the platform must never let it collapse into either "it failed" or "it
    worked". Code catching a broad error and assuming the order never reached the
    broker is code that eventually doubles a position.
    """


class MT5ProtocolError(MT5Error):
    """The terminal returned something this layer cannot read.

    A ``None`` where a structure was promised, a record missing a field the
    operation requires, a payload that is not a mapping. Refused rather than
    coerced: a partially read trade result is exactly the input from which a
    fabricated receipt is built.
    """


class MT5TradeError(MT5Error):
    """A trade record could not be constructed or normalised.

    Raised for a malformed request - a non-positive volume, an operation whose
    required fields are absent - and for a response whose execution figures
    contradict its own status. **A broker rejection is not this exception**: a
    rejection is a successful round trip with an unfavourable answer, and it is
    recorded as an :class:`~aqrp.mt5.trading.ExecutionReceipt` carrying the
    retcode and the reason.
    """


class MT5CapabilityError(MT5Error):
    """A capability was used that the adapter does not declare.

    Tick history from a feed that has none, a close-all from a transport that
    does not implement one, an idempotency token from a terminal that carries no
    field for it. Guarantee 18 in exception form: capabilities are declared and
    checked, never assumed.
    """


class ForbiddenCapabilityError(MT5Error):
    """A public name claims a capability Module 030 must not have.

    Sizing a trade, inventing a stop or a target, generating a signal, choosing
    an instrument, ranking anything. An architecture violation rather than a
    programming mistake, which is why it has its own type and why the message
    names the layer the decision belongs to.
    """
