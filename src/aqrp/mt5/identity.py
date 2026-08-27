"""Which connection, request, response or receipt this is - from content alone.

Every identifier in this package is a digest of the thing it names, with the same
prefixed-digest discipline Modules 022, 025, 026, 028 and 029 already use.
``canonical_json`` and ``hash_value`` are Module 002's and are not reimplemented.

**Seven registers.**

``MT5ConnectionId`` - "which terminal session is this?" The terminal path, the
declared login, the server name and the caller's own label. Prefix ``mc-``.

``MT5RequestId`` - "which request is this?" The operation, the canonical
parameters and the connection it was issued on. Prefix ``mq-``. This is the
register guarantee 17 rests on: two structurally identical trade requests derive
the same identifier, so a duplicate submission is *detectable* rather than merely
regrettable.

``MT5ResponseId`` - "which answer is this?" The request identifier, the status and
the canonical payload. Prefix ``mp-``.

``MT5DataSourceId`` - "where did this data come from?" The connection, the origin
kind and the declared time base. Prefix ``ms-``.

``MT5BatchId`` - "which delivery of bars or ticks is this?" The source, the
symbol, the timeframe, the request identifier and every row in order. Prefix
``mb-``.

``MT5SnapshotId`` - "which state of the account is this?" The connection, the
label and every contained record's identifier in order. Prefix ``mn-``.

``MT5ReceiptId`` - "which execution record is this?" The request identifier, the
outcome, the broker retcode and the executed figures. Prefix ``mr-``.

**What never reaches a digest, and why.**

*The clock.* Every record carries the instants that matter - when a request was
issued, when a response came back, what the broker stamped on a fill - and none
of them is hashed. Two processes issuing the same request must agree on its
identifier, or "have I sent this already?" stops being answerable by comparison,
which is precisely the question guarantee 17 exists to make answerable.

*The password.* A connection identity is derived from the terminal, the login
number and the server name. The credential is never hashed, never stored on the
record and never rendered - see :class:`~aqrp.mt5.terminal.MT5ConnectionConfig`,
which holds it in a form that does not survive ``repr``.

*The host.* Nothing here reads :func:`socket.gethostname`, the process table or
an environment variable. Where a machine has to appear, it appears as a
caller-declared label.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.mt5.errors import MT5SpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "BATCH_ID_PREFIX",
    "CONNECTION_ID_PREFIX",
    "DATA_SOURCE_ID_PREFIX",
    "MT5_CONNECTOR_VERSION",
    "RECEIPT_ID_PREFIX",
    "REQUEST_ID_PREFIX",
    "RESPONSE_ID_PREFIX",
    "SNAPSHOT_ID_PREFIX",
    "batch_identity",
    "canonical_payload",
    "connection_identity",
    "content_digest",
    "data_source_identity",
    "receipt_identity",
    "request_identity",
    "response_identity",
    "snapshot_identity",
]

#: This connectivity layer's own version. Bumped when a change here could alter
#: the identifier an unchanged request derives. It is inside every identifier, so
#: a record written by a different build is never silently mistaken for one
#: written by this one.
MT5_CONNECTOR_VERSION: Final[str] = "1.0.0"

#: Prefix on every connection identifier.
CONNECTION_ID_PREFIX: Final[str] = "mc-"

#: Prefix on every request identifier.
REQUEST_ID_PREFIX: Final[str] = "mq-"

#: Prefix on every response identifier.
RESPONSE_ID_PREFIX: Final[str] = "mp-"

#: Prefix on every data-source identifier.
DATA_SOURCE_ID_PREFIX: Final[str] = "ms-"

#: Prefix on every bar or tick batch identifier.
BATCH_ID_PREFIX: Final[str] = "mb-"

#: Prefix on every account snapshot identifier.
SNAPSHOT_ID_PREFIX: Final[str] = "mn-"

#: Prefix on every execution receipt identifier.
RECEIPT_ID_PREFIX: Final[str] = "mr-"


def canonical_payload(value: Any, *, subject: str) -> str:
    """Render a value as canonical JSON, refusing what cannot be rendered.

    Args:
        value: Any JSON-representable structure.
        subject: What is being serialised, for the error message.

    Returns:
        The canonical JSON text - sorted keys, no incidental whitespace - so two
        structurally equal values produce identical bytes and therefore identical
        digests.

    Raises:
        MT5SpecError: If the value contains something JSON cannot represent.
            Refused at construction rather than at write time, because a record
            that cannot be serialised is a record that cannot be fingerprinted,
            and an unfingerprinted request cannot be checked for duplication.

    Example:
        >>> canonical_payload({"b": 1, "a": 2}, subject="a request")
        '{"a":2,"b":1}'
    """
    try:
        return canonical_json(value)
    except (SerializationError, TypeError, ValueError) as exc:
        message = f"{subject} contains a value that cannot be canonically serialised"
        raise MT5SpecError(message, context={"subject": subject}) from exc


def content_digest(payload: Mapping[str, Any], *, prefix: str, subject: str) -> str:
    """Return a prefixed digest of a canonical payload.

    Args:
        payload: The fields that constitute the record's identity.
        prefix: The register's prefix.
        subject: What is being identified, for the error message.

    Returns:
        The prefixed digest.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    canonical_payload(payload, subject=subject)
    return f"{prefix}{hash_value(payload)}"


def connection_identity(
    *,
    terminal_path: str,
    login: int | None,
    server: str,
    label: str,
) -> str:
    """Return the identifier for a terminal session.

    Args:
        terminal_path: The terminal executable or data path, as declared.
        login: The account number, when one was declared.
        server: The broker's trade server name.
        label: The caller's own name for this connection.

    Returns:
        The ``mc-`` identifier.

    Note:
        The credential is not an input. Two connections differing only in their
        password are the same session by this definition, which is correct: they
        address the same account on the same server through the same terminal.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.connection",
            "connector_version": MT5_CONNECTOR_VERSION,
            "terminal_path": terminal_path,
            "login": login,
            "server": server,
            "label": label,
        },
        prefix=CONNECTION_ID_PREFIX,
        subject="an MT5 connection identity",
    )


def request_identity(
    *,
    operation: str,
    parameters: Mapping[str, Any],
    connection_id: str,
    idempotency_key: str,
) -> str:
    """Return the identifier for one request.

    Args:
        operation: The transport operation's name.
        parameters: The canonical parameters, already sorted.
        connection_id: The connection the request is issued on.
        idempotency_key: The caller's own de-duplication token, or ``""``.

    Returns:
        The ``mq-`` identifier.

    Note:
        No clock reaches this. Two identical requests issued a minute apart
        derive the same identifier, which is the whole point: "is this the same
        order I already sent?" is answered by comparing two strings rather than
        by reasoning about timing.

    Raises:
        MT5SpecError: If the parameters cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.request",
            "connector_version": MT5_CONNECTOR_VERSION,
            "operation": operation,
            "parameters": dict(parameters),
            "connection_id": connection_id,
            "idempotency_key": idempotency_key,
        },
        prefix=REQUEST_ID_PREFIX,
        subject="an MT5 request identity",
    )


def response_identity(
    *,
    request_id: str,
    status: str,
    payload: Mapping[str, Any],
    error: Mapping[str, Any] | None,
) -> str:
    """Return the identifier for one response.

    Args:
        request_id: The request this answers.
        status: The response status.
        payload: The response body.
        error: The broker's failure record, when there is one.

    Returns:
        The ``mp-`` identifier.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.response",
            "connector_version": MT5_CONNECTOR_VERSION,
            "request_id": request_id,
            "status": status,
            "payload": dict(payload),
            "error": None if error is None else dict(error),
        },
        prefix=RESPONSE_ID_PREFIX,
        subject="an MT5 response identity",
    )


def data_source_identity(
    *,
    connection_id: str,
    origin: str,
    time_base: Mapping[str, Any],
    broker_label: str,
) -> str:
    """Return the identifier for a declared source of market data.

    Args:
        connection_id: The connection the data came through.
        origin: Which kind of read produced it.
        time_base: The declared time conversion, canonically.
        broker_label: The caller's name for the broker or feed.

    Returns:
        The ``ms-`` identifier.

    Note:
        The time base is *inside* the identity. Two batches of otherwise
        identical bars read under two different declared server offsets are not
        the same evidence, and a fingerprint that could not tell them apart would
        let one silently stand in for the other.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.data_source",
            "connector_version": MT5_CONNECTOR_VERSION,
            "connection_id": connection_id,
            "origin": origin,
            "time_base": dict(time_base),
            "broker_label": broker_label,
        },
        prefix=DATA_SOURCE_ID_PREFIX,
        subject="an MT5 data source identity",
    )


def batch_identity(
    *,
    source_id: str,
    symbol: str,
    timeframe: str,
    request_id: str,
    rows: Sequence[Mapping[str, Any]],
) -> str:
    """Return the identifier for one delivery of bars or ticks.

    Args:
        source_id: The declared source.
        symbol: The broker's spelling of the symbol.
        timeframe: The timeframe's canonical text, or ``""`` for ticks.
        request_id: The request this batch answers.
        rows: Every row's canonical mapping, in the order it was delivered.

    Returns:
        The ``mb-`` identifier.

    Note:
        Order is part of the identity and the rows are not sorted first. A feed
        that delivered two bars out of order delivered something different from
        one that did not, and guarantee 9 requires that difference to survive
        into the record rather than be tidied away by the fingerprint.

    Raises:
        MT5SpecError: If the rows cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.batch",
            "connector_version": MT5_CONNECTOR_VERSION,
            "source_id": source_id,
            "symbol": symbol,
            "timeframe": timeframe,
            "request_id": request_id,
            "rows": [dict(row) for row in rows],
        },
        prefix=BATCH_ID_PREFIX,
        subject="an MT5 batch identity",
    )


def snapshot_identity(
    *,
    connection_id: str,
    label: str,
    member_ids: Sequence[str],
    body: Mapping[str, Any],
) -> str:
    """Return the identifier for a snapshot of account, position or order state.

    Args:
        connection_id: The connection the snapshot was taken through.
        label: The caller's name for this snapshot.
        member_ids: The contained records' identifiers, in order.
        body: Any scalar fields belonging to the snapshot itself.

    Returns:
        The ``mn-`` identifier.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.snapshot",
            "connector_version": MT5_CONNECTOR_VERSION,
            "connection_id": connection_id,
            "label": label,
            "member_ids": list(member_ids),
            "body": dict(body),
        },
        prefix=SNAPSHOT_ID_PREFIX,
        subject="an MT5 snapshot identity",
    )


def receipt_identity(
    *,
    request_id: str,
    outcome: str,
    retcode: int | None,
    executed: Mapping[str, Any],
) -> str:
    """Return the identifier for one execution receipt.

    Args:
        request_id: The trade request this receipt answers.
        outcome: This platform's classification of how it ended.
        retcode: The broker's own return code, preserved verbatim.
        executed: The executed figures - price, volume, order, deal and position
            identifiers.

    Returns:
        The ``mr-`` identifier.

    Note:
        The retcode is inside the identity as the broker's own integer. A build
        that has never seen that retcode still fingerprints it correctly, because
        nothing here needs to understand a number in order to record it.

    Raises:
        MT5SpecError: If the payload cannot be canonically serialised.
    """
    return content_digest(
        {
            "kind": "mt5.receipt",
            "connector_version": MT5_CONNECTOR_VERSION,
            "request_id": request_id,
            "outcome": outcome,
            "retcode": retcode,
            "executed": dict(executed),
        },
        prefix=RECEIPT_ID_PREFIX,
        subject="an MT5 execution receipt identity",
    )
