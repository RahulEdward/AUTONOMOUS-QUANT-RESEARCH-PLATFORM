"""The connection lifecycle, owned by an object rather than by the process.

Guarantees 1, 2 and 3, in one class.

    *No MT5 connection is created at module import time.*
    *Connections are explicit and lifecycle-managed.*
    *No hidden singleton or global terminal connection.*

The ``MetaTrader5`` package is a global. ``MetaTrader5.initialize()`` mutates
process state, ``MetaTrader5.shutdown()`` mutates it back, and every other call
in that package reads it. Two libraries in one process that both call
``initialize`` are two libraries fighting over one terminal, and the loser does
not find out.

This module does not fix that - nothing can, from inside the process - but it
refuses to *hide* it. A :class:`MT5Connection` is an object a caller creates,
opens, uses and closes. There is no module-level connection here, no
``get_connection()``, no lazy singleton, no ``atexit`` hook. If a caller wants
two connections they construct two, and each carries its own identity into every
request it issues, so a response that came back through the wrong one is a
detectable error rather than a silent misattribution.

**The states, and why there are six.** ``DISCONNECTED`` is where every connection
starts and is not the same as ``CLOSED``, which is where a finished one ends;
telling "never opened" from "opened and finished" is what makes a lifecycle bug
readable in a log. ``FAILED`` is not ``CLOSED`` either, because a terminal that
refused a login and a caller who finished their work call for different
responses. ``CONNECTING`` and ``CLOSING`` exist so that a request arriving
mid-transition is refused with an accurate message rather than racing.

**A connection is never reopened in place.** ``CLOSED`` and ``FAILED`` are
terminal. Reopening would mean a connection identity outliving the session it
identified, and every record produced before the reopen would silently claim
kinship with records produced after it. Callers construct a new connection, which
is cheap and says what happened.

**Nothing here retries.** :meth:`MT5Connection.open` calls the transport once. A
caller who wants to try again constructs a new connection and tries again, having
decided to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Self

from aqrp.mt5.capabilities import MT5Capabilities
from aqrp.mt5.enums import MT5ConnectionState, MT5Operation, MT5ResponseStatus
from aqrp.mt5.errors import MT5ConnectionError, MT5TimeoutError
from aqrp.mt5.guard import check_identity_matches
from aqrp.mt5.serialization import field_str, stamp, timestamp_to_text
from aqrp.mt5.terminal import MT5ConnectionConfig, MT5Terminal, MT5TerminalIdentity
from aqrp.mt5.transport import MT5Request, MT5RequestContext, MT5Response

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from types import TracebackType

    from aqrp.core.clock import Clock
    from aqrp.mt5.transport import MT5Transport

__all__ = ["MT5Connection", "MT5ConnectionStatus"]

#: The states from which a request may be issued. A frozenset rather than a
#: comparison, so adding a state is an edit to data and cannot accidentally widen
#: what is permitted.
_REQUESTABLE: Final[frozenset[MT5ConnectionState]] = frozenset({MT5ConnectionState.CONNECTED})

#: The states a connection can never leave.
_TERMINAL: Final[frozenset[MT5ConnectionState]] = frozenset(
    {MT5ConnectionState.CLOSED, MT5ConnectionState.FAILED}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5ConnectionStatus:
    """A reading of where a connection is, and how it got there.

    A **snapshot**, not a live view. It was true when it was taken; asking the
    connection again produces a new one. This is deliberate: a status object that
    updated itself would be a shared mutable view of terminal state, which is the
    thing this module exists not to have.

    Attributes:
        connection_id: The session this describes.
        label: The caller's name for it.
        state: Where it is in its lifecycle.
        reason: Why, for the states that need one - a refused login, a terminal
            that went away. Required for ``FAILED``.
        terminal: What the terminal reported about itself, if anything yet.
        capabilities: What this terminal was declared able to do.
        opened_at: When ``open()`` succeeded. ``None`` until it has.
        closed_at: When the connection reached a terminal state.
        request_count: How many requests have been issued on it. A count of
            round trips, not a judgement about any of them.

    Example:
        >>> status = MT5ConnectionStatus(
        ...     connection_id="mc-1", label="demo", state=MT5ConnectionState.DISCONNECTED
        ... )
        >>> status.is_usable
        False
    """

    connection_id: str
    label: str
    state: MT5ConnectionState
    reason: str = ""
    terminal: MT5TerminalIdentity = field(default_factory=MT5TerminalIdentity)
    capabilities: MT5Capabilities = field(default_factory=MT5Capabilities)
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    request_count: int = 0

    @property
    def is_usable(self) -> bool:
        """Return whether a request may be issued right now.

        Returns:
            ``True`` only in ``CONNECTED``. Note that this says nothing about
            whether the *terminal* is still there - only a request can establish
            that, and a connector that claimed otherwise would be reporting a
            fact it last checked some time ago.
        """
        return self.state in _REQUESTABLE

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this status.

        Returns:
            The status, schema-stamped.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "label": self.label,
                "state": str(self.state),
                "reason": self.reason,
                "terminal": self.terminal.to_dict(),
                "capabilities": self.capabilities.to_dict(),
                "opened_at": None if self.opened_at is None else timestamp_to_text(self.opened_at),
                "closed_at": None if self.closed_at is None else timestamp_to_text(self.closed_at),
                "request_count": self.request_count,
            }
        )


class MT5Connection:
    """One explicit, lifecycle-managed session with one MetaTrader terminal.

    Constructed, opened, used, closed. Never discovered, never shared, never
    global.

    Args:
        config: The caller's declaration of which terminal and which account.
        transport: The seam to the terminal. Injected rather than constructed
            here, which is what keeps this class free of any dependency on the
            ``MetaTrader5`` package - and what lets the lifecycle be exercised
            against a recorded transport with no terminal present.
        capabilities: What this terminal, broker and transport were declared able
            to do. Guarantee 18.
        clock: Where instants come from. Injected so that a record's timestamps
            are reproducible under a frozen clock; nothing derived from it
            reaches an identity.
        caller: The caller's name for itself, stamped on every request context.

    Raises:
        MT5ConnectionError: From :meth:`open`, :meth:`close` and :meth:`send`,
            when the lifecycle does not permit what was asked.

    Example:
        >>> from aqrp.mt5.replay import RecordedTransport
        >>> connection = MT5Connection(
        ...     config=MT5ConnectionConfig(label="demo"),
        ...     transport=RecordedTransport(),
        ... )
        >>> connection.state
        <MT5ConnectionState.DISCONNECTED: 'disconnected'>
        >>> with connection.open() as live:
        ...     live.state
        <MT5ConnectionState.CONNECTED: 'connected'>
        >>> connection.state
        <MT5ConnectionState.CLOSED: 'closed'>
    """

    def __init__(
        self,
        *,
        config: MT5ConnectionConfig,
        transport: MT5Transport,
        capabilities: MT5Capabilities | None = None,
        clock: Clock | None = None,
        caller: str = "",
    ) -> None:
        """Construct a connection, opening nothing.

        Args:
            config: The caller's declaration.
            transport: The seam to the terminal.
            capabilities: The declared capability set.
            clock: The instant source; the system clock when omitted.
            caller: The caller's name for itself.
        """
        self._config = config
        self._transport = transport
        self._capabilities = capabilities if capabilities is not None else MT5Capabilities()
        self._clock = clock
        self._caller = caller.strip()
        self._state = MT5ConnectionState.DISCONNECTED
        self._reason = ""
        self._terminal = MT5TerminalIdentity()
        self._opened_at: datetime | None = None
        self._closed_at: datetime | None = None
        self._request_count = 0

    @property
    def config(self) -> MT5ConnectionConfig:
        """Return the declaration this connection was built from."""
        return self._config

    @property
    def connection_id(self) -> str:
        """Return this session's ``mc-`` identity.

        Returns:
            The identifier every request issued on this connection carries, and
            which every response must echo.
        """
        return self._config.connection_id

    @property
    def state(self) -> MT5ConnectionState:
        """Return the current lifecycle state."""
        return self._state

    @property
    def capabilities(self) -> MT5Capabilities:
        """Return what this terminal and transport were declared able to do."""
        return self._capabilities

    @property
    def terminal(self) -> MT5Terminal:
        """Return the terminal record: declaration, identity and capabilities.

        Returns:
            A value assembled fresh from this connection's current knowledge.
            Immutable, so a caller holding one cannot alter what the connection
            believes, and cannot observe a later change through it either.
        """
        return MT5Terminal(
            config=self._config, identity=self._terminal, capabilities=self._capabilities
        )

    def status(self) -> MT5ConnectionStatus:
        """Return a snapshot of where this connection is.

        Returns:
            The status as of this call. A new object each time: there is no live
            view, because a live view of terminal state shared between callers is
            precisely the shared mutable state this module refuses to have.
        """
        return MT5ConnectionStatus(
            connection_id=self.connection_id,
            label=self._config.label,
            state=self._state,
            reason=self._reason,
            terminal=self._terminal,
            capabilities=self._capabilities,
            opened_at=self._opened_at,
            closed_at=self._closed_at,
            request_count=self._request_count,
        )

    def open(self) -> Self:
        """Open the session, once.

        Sends exactly one :data:`~aqrp.mt5.enums.MT5Operation.TERMINAL_INFO`
        request through the transport and records what the terminal said about
        itself. Nothing is retried and nothing is assumed: a transport that
        answers with an error leaves this connection ``FAILED`` with the
        terminal's own message on the record.

        Returns:
            This connection, so it reads as a context manager.

        Raises:
            MT5ConnectionError: If the connection has already been opened, is
                mid-transition, or has reached a terminal state - and if the
                terminal refused. A refusal is a lifecycle failure rather than a
                value because there is no session to return.
            MT5TimeoutError: If the deadline expired before the terminal
                answered. Its own exception so that a caller cannot treat "the
                terminal is slow" as "the terminal said no".
        """
        if self._state is not MT5ConnectionState.DISCONNECTED:
            message = "an MT5 connection may only be opened once"
            raise MT5ConnectionError(
                message,
                context={
                    "label": self._config.label,
                    "state": str(self._state),
                    "remedy": "construct a new MT5Connection",
                },
            )
        self._state = MT5ConnectionState.CONNECTING
        request = self._build_request(MT5Operation.TERMINAL_INFO, {})
        response = self._transport.send(request)
        self._verify(request, response)
        if response.status is MT5ResponseStatus.TIMEOUT:
            self._fail("the terminal did not answer before the deadline expired")
            message = "opening an MT5 connection timed out"
            raise MT5TimeoutError(
                message,
                context={"label": self._config.label, "request_id": request.request_id},
            )
        if not response.is_ok:
            described = response.error.describe() if response.error else str(response.status)
            self._fail(described)
            message = "the MetaTrader terminal refused the connection"
            raise MT5ConnectionError(
                message,
                context={
                    "label": self._config.label,
                    "status": str(response.status),
                    "terminal_said": described,
                },
            )
        self._terminal = _identity_from_payload(response.payload)
        self._state = MT5ConnectionState.CONNECTED
        self._opened_at = self._now()
        return self

    def close(self) -> MT5ConnectionStatus:
        """Close the session.

        Idempotent for an already-closed connection and for one that never
        opened, because a caller unwinding from an error should not have to know
        which. A ``FAILED`` connection stays ``FAILED``: closing does not erase
        why it failed.

        Returns:
            The final status.

        Raises:
            MT5ConnectionError: If a close is already in flight.
        """
        if self._state is MT5ConnectionState.CLOSING:
            message = "an MT5 connection is already closing"
            raise MT5ConnectionError(message, context={"label": self._config.label})
        if self._state in _TERMINAL:
            return self.status()
        if self._state is MT5ConnectionState.DISCONNECTED:
            self._state = MT5ConnectionState.CLOSED
            self._closed_at = self._now()
            return self.status()
        self._state = MT5ConnectionState.CLOSING
        self._state = MT5ConnectionState.CLOSED
        self._closed_at = self._now()
        return self.status()

    def send(self, operation: MT5Operation, parameters: Mapping[str, Any]) -> MT5Response:
        """Issue one request on this connection and return what came back.

        Args:
            operation: The operation to perform.
            parameters: Its canonical arguments.

        Returns:
            The answer, whatever it was. A broker failure comes back as a
            non-``OK`` :class:`~aqrp.mt5.transport.MT5Response` rather than an
            exception, so the retcode and the message survive into whatever
            record the caller writes.

        Raises:
            MT5ConnectionError: If the connection is not open.
            MT5IdentityMismatchError: If the answer does not belong to this
                connection or to this request.
        """
        if self._state not in _REQUESTABLE:
            message = "an MT5 request was issued on a connection that is not open"
            raise MT5ConnectionError(
                message,
                context={
                    "label": self._config.label,
                    "state": str(self._state),
                    "operation": str(operation),
                },
            )
        request = self._build_request(operation, parameters)
        response = self._transport.send(request)
        self._verify(request, response)
        self._request_count += 1
        return response

    def request_context(
        self, *, idempotency_key: str = "", correlation_id: str = ""
    ) -> MT5RequestContext:
        """Return a request context bound to this connection.

        Args:
            idempotency_key: The caller's de-duplication token, where they have
                one. Carried into the request identity, which is what makes a
                duplicate submission detectable.
            correlation_id: The caller's identifier for the wider operation.

        Returns:
            The context.
        """
        return MT5RequestContext(
            connection_id=self.connection_id,
            caller=self._caller,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )

    def __enter__(self) -> Self:
        """Open the connection on entry.

        Returns:
            This connection, opened.

        Raises:
            MT5ConnectionError: If it is not in a state that permits opening.
        """
        if self._state is MT5ConnectionState.DISCONNECTED:
            return self.open()
        if self._state in _REQUESTABLE:
            return self
        message = "an MT5 connection cannot be entered from this state"
        raise MT5ConnectionError(
            message, context={"label": self._config.label, "state": str(self._state)}
        )

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection on exit, whether or not the body raised.

        Args:
            exc_type: The exception type, if the body raised.
            exc: The exception, if the body raised.
            traceback: The traceback, if the body raised.
        """
        self.close()

    def __repr__(self) -> str:
        """Return a representation naming the session and its state.

        Returns:
            The label, the identity and the state. The credential is not in
            :class:`~aqrp.mt5.terminal.MT5ConnectionConfig`'s ``repr`` and is not
            here either.
        """
        return (
            f"MT5Connection(label={self._config.label!r}, "
            f"connection_id={self.connection_id!r}, state={self._state.value!r})"
        )

    def _build_request(self, operation: MT5Operation, parameters: Mapping[str, Any]) -> MT5Request:
        """Build a request bound to this connection.

        Args:
            operation: The operation.
            parameters: Its arguments.

        Returns:
            The request, carrying this connection's identity and the configured
            deadline.
        """
        return MT5Request(
            operation=operation,
            parameters=parameters,
            context=self.request_context(),
            timeout_seconds=self._config.timeout_seconds,
            issued_at=self._now(),
        )

    def _verify(self, request: MT5Request, response: MT5Response) -> None:
        """Refuse a response that belongs to another connection or request.

        Args:
            request: What was sent.
            response: What came back.

        Raises:
            MT5IdentityMismatchError: If either identity disagrees.
        """
        check_identity_matches(
            expected_connection_id=self.connection_id,
            actual_connection_id=response.connection_id,
            expected_request_id=request.request_id,
            actual_request_id=response.request_id,
        )

    def _fail(self, reason: str) -> None:
        """Move this connection into ``FAILED`` with a stated reason.

        Args:
            reason: Why it failed, in the terminal's own words where there are
                any. A failure with no reason is indistinguishable from a bug
                in this module.
        """
        self._state = MT5ConnectionState.FAILED
        self._reason = reason
        self._closed_at = self._now()

    def _now(self) -> datetime | None:
        """Return the current instant from the injected clock.

        Returns:
            The instant, or ``None`` when no clock was injected. ``None`` rather
            than a system read: a timestamp nobody asked for is a timestamp that
            makes two otherwise identical records differ, and every identity in
            this package is deliberately clock-free.
        """
        return None if self._clock is None else self._clock.now()


def _identity_from_payload(payload: Mapping[str, Any]) -> MT5TerminalIdentity:
    """Read a terminal's self-description out of a response payload.

    Args:
        payload: The ``TERMINAL_INFO`` response body.

    Returns:
        The identity, with every field taken verbatim and anything unrecognised
        kept in ``extra`` rather than discarded. A terminal that reports a field
        this build has never heard of is reporting something true.
    """
    known = {
        "name",
        "company",
        "path",
        "data_path",
        "build",
        "version",
        "connected",
        "trade_allowed",
    }
    build = payload.get("build")
    connected = payload.get("connected")
    trade_allowed = payload.get("trade_allowed")
    return MT5TerminalIdentity(
        name=field_str(payload, "name"),
        company=field_str(payload, "company"),
        path=field_str(payload, "path"),
        data_path=field_str(payload, "data_path"),
        build=None if build is None else int(build),
        version=field_str(payload, "version"),
        connected=None if connected is None else bool(connected),
        trade_allowed=None if trade_allowed is None else bool(trade_allowed),
        extra={key: value for key, value in payload.items() if key not in known},
    )
