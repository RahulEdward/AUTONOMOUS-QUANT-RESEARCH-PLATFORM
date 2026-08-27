"""Every external operation, as an explicit request and an explicit response.

Guarantee 6: *every external operation must have an explicit request/response
model and deterministic serialization.* This module is that model.

Four records and one protocol.

:class:`MT5RequestContext`
    Who is asking, on which connection, under whose correlation identifier, and
    with what de-duplication token. Guarantee 5: every request has explicit
    identity and context. A context-free request is one that cannot be attributed
    afterwards, and with two connectors open, cannot be routed safely either.

:class:`MT5Request`
    One nameable operation and its canonical parameters. Fingerprints to an
    ``mq-`` identifier derived from the operation, the parameters, the connection
    and the idempotency key - and from no clock, so two identical submissions
    derive the same string. That is guarantee 17: a duplicate is *detectable*.

:class:`MT5ErrorRecord`
    What the terminal said when it failed. A **value**, not an exception - see
    :class:`~aqrp.mt5.errors.MT5Error`. A broker's retcode and message are
    information the platform must keep and fingerprint; a traceback is not.

:class:`MT5Response`
    The answer, its status, its payload, and the identity of what produced it.
    Every response carries the request identifier and the connection identifier,
    which is what :func:`~aqrp.mt5.guard.check_identity_matches` verifies.

:class:`MT5Transport`
    The seam. Everything above this line is AQRP; everything below it knows what
    a MetaTrader terminal is. The rest of the platform depends on the protocol
    and never on the ``MetaTrader5`` package - which is what lets the core import
    and operate on a machine with no terminal installed.

**There is no retry here.** Not a retry count, not a backoff, not an "attempt"
field. A transport that re-sent an order send would be changing trading
semantics without anybody having asked: a re-sent order is a second order until
the broker says otherwise. The idempotency key exists so that a caller who
decides to re-send can *detect* the duplicate; deciding to re-send is the
caller's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.mt5.enums import MT5Operation, MT5ResponseStatus
from aqrp.mt5.errors import MT5SpecError
from aqrp.mt5.identity import request_identity, response_identity
from aqrp.mt5.serialization import (
    field_int,
    field_mapping,
    field_number,
    field_str,
    read_schema_version,
    require_text,
    sorted_mapping,
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = [
    "MT5ErrorRecord",
    "MT5Request",
    "MT5RequestContext",
    "MT5Response",
    "MT5Transport",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5RequestContext:
    """Who is asking, on which connection, and under what correlation.

    Attributes:
        connection_id: The ``mc-`` identity of the session this request belongs
            to. Required. Guarantee 4 depends on it: a request that did not say
            which terminal it was for could be answered by any of them.
        caller: The caller's own name for itself - a service, a CLI command, a
            notebook. Recorded for attribution, never interpreted.
        correlation_id: The caller's identifier for the wider operation this
            request is part of, so a broker round trip can be joined to whatever
            asked for it.
        idempotency_key: The caller's de-duplication token. Carried into the
            request identity and, where the terminal supports it, onto the order
            itself as a magic number or comment. Empty means the caller declared
            none, which is honest and is recorded as such.
        metadata: Free-form annotations.

    Raises:
        MT5SpecError: If the connection identity is blank or the metadata is not
            canonically serialisable.

    Example:
        >>> context = MT5RequestContext(connection_id="mc-abc", caller="research-cli")
        >>> context.idempotency_key
        ''
    """

    connection_id: str
    caller: str = ""
    correlation_id: str = ""
    idempotency_key: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the context and refuse one with no connection.

        Raises:
            MT5SpecError: If the connection identity is blank.
        """
        object.__setattr__(
            self,
            "connection_id",
            require_text(
                self.connection_id, field="connection_id", subject="an MT5 request context"
            ),
        )
        object.__setattr__(self, "caller", self.caller.strip())
        object.__setattr__(self, "correlation_id", self.correlation_id.strip())
        object.__setattr__(self, "idempotency_key", self.idempotency_key.strip())
        object.__setattr__(self, "metadata", sorted_mapping(dict(self.metadata)))

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this context.

        Returns:
            The context, schema-stamped.
        """
        return stamp(
            {
                "connection_id": self.connection_id,
                "caller": self.caller,
                "correlation_id": self.correlation_id,
                "idempotency_key": self.idempotency_key,
                "metadata": dict(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5RequestContext:
        """Rebuild a context from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The context.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 request context")
        return cls(
            connection_id=field_str(payload, "connection_id"),
            caller=field_str(payload, "caller"),
            correlation_id=field_str(payload, "correlation_id"),
            idempotency_key=field_str(payload, "idempotency_key"),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Request:
    """One nameable operation against a terminal, and its canonical parameters.

    Attributes:
        operation: What is being asked for. A closed vocabulary, so no adapter
            can grow a private side channel that no capability governs.
        parameters: The operation's arguments, canonically sorted. Anything JSON
            can represent; anything it cannot is refused at construction.
        context: Who is asking and on which connection.
        timeout_seconds: The deadline. ``None`` means the transport's own.
        issued_at: When the caller built the request. Metadata; **reaches no
            digest**, which is what makes two identical submissions comparable.

    Raises:
        MT5SpecError: If the parameters are not canonically serialisable, or the
            timeout is present and not positive.

    Example:
        >>> request = MT5Request(
        ...     operation=MT5Operation.SYMBOL_INFO,
        ...     parameters={"symbol": "EURUSD"},
        ...     context=MT5RequestContext(connection_id="mc-abc"),
        ... )
        >>> request.request_id.startswith("mq-")
        True
        >>> request.request_id == request.replace_parameters({"symbol": "EURUSD"}).request_id
        True
    """

    operation: MT5Operation
    parameters: Mapping[str, Any] = field(default_factory=dict)
    context: MT5RequestContext
    timeout_seconds: float | None = None
    issued_at: datetime | None = None

    def __post_init__(self) -> None:
        """Canonicalise the parameters and refuse an impossible deadline.

        Raises:
            MT5SpecError: If the timeout is present and not positive.
        """
        object.__setattr__(self, "parameters", sorted_mapping(dict(self.parameters)))
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            message = "an MT5 request timeout must be positive"
            raise MT5SpecError(
                message,
                context={
                    "operation": str(self.operation),
                    "timeout_seconds": self.timeout_seconds,
                },
            )

    @property
    def request_id(self) -> str:
        """Return this request's content identity.

        Returns:
            The ``mq-`` identifier, derived from the operation, the parameters,
            the connection and the idempotency key. Two structurally identical
            requests - issued a minute apart, in different processes - derive the
            same string, which is what makes a duplicate submission detectable
            by comparison rather than by guesswork.

        Raises:
            MT5SpecError: If the parameters cannot be canonically serialised.
        """
        return request_identity(
            operation=str(self.operation),
            parameters=self.parameters,
            connection_id=self.context.connection_id,
            idempotency_key=self.context.idempotency_key,
        )

    def replace_parameters(self, parameters: Mapping[str, Any]) -> MT5Request:
        """Return a new request with different parameters.

        Args:
            parameters: The replacement arguments.

        Returns:
            A new request. This value is immutable, so a transport that must
            adjust an argument produces a new request - with a new identity -
            rather than editing one the caller is holding and leaving two
            different things sharing a fingerprint.
        """
        return MT5Request(
            operation=self.operation,
            parameters=parameters,
            context=self.context,
            timeout_seconds=self.timeout_seconds,
            issued_at=self.issued_at,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this request.

        Returns:
            The request, schema-stamped, with its identity included so a stored
            request can be matched without recomputing it.
        """
        return stamp(
            {
                "operation": str(self.operation),
                "parameters": dict(self.parameters),
                "context": self.context.to_dict(),
                "timeout_seconds": self.timeout_seconds,
                "issued_at": None if self.issued_at is None else timestamp_to_text(self.issued_at),
                "request_id": self.request_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Request:
        """Rebuild a request from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The request.

        Raises:
            MT5SpecError: If the schema version is unsupported, the operation is
                not one this build knows, or a field is malformed.
        """
        read_schema_version(payload, record="mt5 request")
        operation_text = field_str(payload, "operation")
        try:
            operation = MT5Operation(operation_text)
        except ValueError as exc:
            message = "a stored MT5 request names an operation this build does not know"
            raise MT5SpecError(message, context={"found": operation_text}) from exc
        issued = payload.get("issued_at")
        return cls(
            operation=operation,
            parameters=field_mapping(payload, "parameters"),
            context=MT5RequestContext.from_dict(field_mapping(payload, "context")),
            timeout_seconds=field_number(payload, "timeout_seconds"),
            issued_at=None
            if issued is None
            else timestamp_from_text(str(issued), field="issued_at"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5ErrorRecord:
    """What the terminal said when something went wrong. A value, not a raise.

    Attributes:
        code: The terminal's own code - ``last_error()``'s integer, or a trade
            retcode. **Preserved verbatim.** A code this build has never seen is
            still stored, because a number nobody recognises is still evidence.
        message: The terminal's own message text, verbatim.
        source: Where the code came from - ``"last_error"``, ``"retcode"``,
            ``"transport"`` - so a reader knows which vocabulary to look it up
            in. Two different MetaTrader numbering schemes reach this record and
            confusing them turns "no prices" into "invalid volume".
        detail: Anything else the terminal supplied.

    Raises:
        MT5SpecError: If the detail is not canonically serialisable.

    Example:
        >>> record = MT5ErrorRecord(code=10004, message="Requote", source="retcode")
        >>> record.describe()
        'retcode 10004: Requote'
    """

    code: int | None = None
    message: str = ""
    source: str = ""
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the text fields and sort the detail mapping."""
        object.__setattr__(self, "message", self.message.strip())
        object.__setattr__(self, "source", self.source.strip())
        object.__setattr__(self, "detail", sorted_mapping(dict(self.detail)))

    def describe(self) -> str:
        """Return a one-line human description.

        Returns:
            The source, the code and the message, with absent parts omitted
            rather than rendered as zeros or blanks.
        """
        head = f"{self.source} {self.code}" if self.source else str(self.code)
        if self.code is None:
            head = self.source or "mt5 error"
        return f"{head}: {self.message}" if self.message else head

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this failure.

        Returns:
            The record, schema-stamped.
        """
        return stamp(
            {
                "code": self.code,
                "message": self.message,
                "source": self.source,
                "detail": dict(self.detail),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5ErrorRecord:
        """Rebuild a failure record from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The record.

        Raises:
            MT5SpecError: If the schema version is unsupported or a field is
                malformed.
        """
        read_schema_version(payload, record="mt5 error record")
        return cls(
            code=field_int(payload, "code"),
            message=field_str(payload, "message"),
            source=field_str(payload, "source"),
            detail=field_mapping(payload, "detail"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5Response:
    """One terminal answer, with its status, its body and its provenance.

    Attributes:
        request_id: The request this answers. Checked against the request that
            was sent; a mismatch is
            :class:`~aqrp.mt5.errors.MT5IdentityMismatchError`.
        connection_id: The session that produced it. Checked the same way.
        status: How the round trip ended. ``TIMEOUT`` and ``UNAVAILABLE`` are
            distinct from ``ERROR`` because guarantee 16 turns on the difference.
        payload: The body, as canonical data. Empty for a failure.
        error: What the terminal said, when it said anything.
        received_at: When the answer arrived. Metadata; reaches no digest.
        transport_label: The caller's name for the transport that produced this,
            recorded so a replayed capture is never mistaken for a live read.

    Raises:
        MT5SpecError: If the payload is not canonically serialisable, or an
            ``OK`` response carries an error record, or a failed response carries
            a payload.

    Example:
        >>> response = MT5Response(
        ...     request_id="mq-1",
        ...     connection_id="mc-1",
        ...     status=MT5ResponseStatus.OK,
        ...     payload={"bid": 1.085},
        ... )
        >>> response.is_ok
        True
        >>> response.response_id.startswith("mp-")
        True
    """

    request_id: str
    connection_id: str
    status: MT5ResponseStatus
    payload: Mapping[str, Any] = field(default_factory=dict)
    error: MT5ErrorRecord | None = None
    received_at: datetime | None = None
    transport_label: str = ""

    def __post_init__(self) -> None:
        """Refuse a response that contradicts its own status.

        Raises:
            MT5SpecError: If a successful response carries a failure record, or a
                failed one carries a body. Both are refused because either would
                let a caller reading only the payload proceed as though a failed
                call had succeeded - which is guarantee 15 at the transport
                level.
        """
        object.__setattr__(
            self,
            "request_id",
            require_text(self.request_id, field="request_id", subject="an MT5 response"),
        )
        object.__setattr__(
            self,
            "connection_id",
            require_text(self.connection_id, field="connection_id", subject="an MT5 response"),
        )
        object.__setattr__(self, "payload", sorted_mapping(dict(self.payload)))
        object.__setattr__(self, "transport_label", self.transport_label.strip())
        if self.status is MT5ResponseStatus.OK and self.error is not None:
            message = "an MT5 response is declared successful and carries a failure record"
            raise MT5SpecError(
                message,
                context={"request_id": self.request_id, "error": self.error.describe()},
            )
        if self.status is not MT5ResponseStatus.OK and self.payload:
            message = "an MT5 response that failed carries a payload"
            raise MT5SpecError(
                message,
                context={
                    "request_id": self.request_id,
                    "status": str(self.status),
                    "keys": sorted(self.payload),
                },
            )

    @property
    def is_ok(self) -> bool:
        """Return whether the round trip succeeded.

        Returns:
            ``True`` only for ``OK``. In particular a ``TIMEOUT`` is not ``True``
            and is not ``False``-with-a-reason either: callers must read
            :attr:`status` to tell "it failed" from "nobody knows".
        """
        return self.status is MT5ResponseStatus.OK

    @property
    def response_id(self) -> str:
        """Return this response's content identity.

        Returns:
            The ``mp-`` identifier, derived from the request identity, the status
            and the body. No clock reaches it, so the same answer to the same
            question fingerprints the same in every process that reads it.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return response_identity(
            request_id=self.request_id,
            status=str(self.status),
            payload=self.payload,
            error=None if self.error is None else self.error.to_dict(),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this response.

        Returns:
            The response, schema-stamped, with its identity included.
        """
        return stamp(
            {
                "request_id": self.request_id,
                "connection_id": self.connection_id,
                "status": str(self.status),
                "payload": dict(self.payload),
                "error": None if self.error is None else self.error.to_dict(),
                "received_at": (
                    None if self.received_at is None else timestamp_to_text(self.received_at)
                ),
                "transport_label": self.transport_label,
                "response_id": self.response_id,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5Response:
        """Rebuild a response from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The response.

        Raises:
            MT5SpecError: If the schema version is unsupported, the status is not
                one this build knows, or a field is malformed.
        """
        read_schema_version(payload, record="mt5 response")
        status_text = field_str(payload, "status")
        try:
            status = MT5ResponseStatus(status_text)
        except ValueError as exc:
            message = "a stored MT5 response names a status this build does not know"
            raise MT5SpecError(message, context={"found": status_text}) from exc
        stored_error = payload.get("error")
        received = payload.get("received_at")
        return cls(
            request_id=field_str(payload, "request_id"),
            connection_id=field_str(payload, "connection_id"),
            status=status,
            payload=field_mapping(payload, "payload"),
            error=None if stored_error is None else MT5ErrorRecord.from_dict(dict(stored_error)),
            received_at=(
                None
                if received is None
                else timestamp_from_text(str(received), field="received_at")
            ),
            transport_label=field_str(payload, "transport_label"),
        )


@runtime_checkable
class MT5Transport(Protocol):
    """The seam between AQRP and a MetaTrader terminal.

    Everything above this protocol is platform code; everything below it is
    allowed to know that ``MetaTrader5`` exists. Nothing else in AQRP imports
    that package, which is what lets the core install and operate on a machine
    with no terminal - guarantee 1 and the "keep the MT5 package optional"
    requirement, in one line of design.

    **An implementation never raises for a broker failure.** A refused login, a
    rejected order, an unknown symbol and an expired deadline are all *answers*,
    returned as an :class:`MT5Response` with the appropriate status and an
    :class:`MT5ErrorRecord`. Exceptions are reserved for the transport being
    unable to function at all - no ``MetaTrader5`` package, a request it cannot
    name. The distinction is the reason a rejection cannot be lost: a value
    survives into a record, and a traceback unwinds past the place the record
    would have been written.
    """

    @property
    def label(self) -> str:
        """Return the caller's name for this transport.

        Returns:
            A label recorded on every response, so a replayed capture is never
            mistaken for a live terminal read.
        """
        ...

    def send(self, request: MT5Request) -> MT5Response:
        """Perform one operation and return what came back.

        Args:
            request: The operation and its canonical parameters.

        Returns:
            The answer, whatever it was. A broker failure is an
            :class:`MT5Response` with a non-``OK`` status, never an exception.

        Raises:
            MT5PackageUnavailableError: If this transport needs the
                ``MetaTrader5`` package and it is not installed.
            MT5CapabilityError: If the operation is one this transport does not
                implement.
        """
        ...
