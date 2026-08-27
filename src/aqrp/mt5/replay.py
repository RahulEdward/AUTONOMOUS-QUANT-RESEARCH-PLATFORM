"""A transport that answers from a recording instead of from a terminal.

Not a test double. This is a real transport with a real use: capture what a
terminal said once, and replay it deterministically afterwards - in CI, on a
machine with no MetaTrader, or when reproducing a study whose broker has since
changed its history. It is the concrete reason
:data:`~aqrp.mt5.enums.MT5DataOrigin.CALLER_SUPPLIED` and
:attr:`~aqrp.mt5.market_data.DataSourceIdentity.transport_label` exist: every
record this transport produces says, on its face, that it came from a recording.

**It never invents an answer.** A request with no recorded response returns
:data:`~aqrp.mt5.enums.MT5ResponseStatus.UNAVAILABLE` with a stated reason,
never an empty success. That distinction is guarantee 15 applied to the replay
case: a recording that does not cover a window must not look like a market that
was quiet.

**Keyed by request identity, not by call order.** A recording maps
``mq-`` identifiers to responses. Two identical requests get the same recorded
answer however they are interleaved, and a caller replaying a session in a
different order gets the same data rather than a shifted one. It also means a
recording is *auditable*: the key is a content digest of the operation and its
parameters, so what a recorded answer is an answer *to* can be checked rather
than assumed.

**The identity checks still apply.** Replayed responses carry the connection and
request identities of the request they answer, so
:func:`~aqrp.mt5.guard.check_identity_matches` runs against replayed traffic
exactly as it runs against live traffic. A recording taken against one account
cannot be replayed into a connection for another without failing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.mt5.enums import MT5Operation, MT5ResponseStatus
from aqrp.mt5.errors import MT5SpecError
from aqrp.mt5.transport import MT5ErrorRecord, MT5Response

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.mt5.transport import MT5Request

__all__ = ["RecordedTransport"]

#: The payload a bare ``TERMINAL_INFO`` answers with when a recording supplies
#: none. It is not terminal data: every field is empty or absent, which is what
#: lets a lifecycle be exercised without any record claiming a build number no
#: terminal reported.
_EMPTY_TERMINAL_INFO: Mapping[str, Any] = {}


class RecordedTransport:
    """Answers requests from a recording, and refuses what it has not got.

    Args:
        responses: A mapping from ``mq-`` request identity to the payload that
            request should answer with. Supplied by whoever made the recording.
        errors: A mapping from request identity to the failure that request
            should answer with, for recording a broker refusal faithfully.
        label: The caller's name for this transport. Stamped on every response,
            so a replayed record is never mistaken for a live terminal read.
        allow_terminal_info: Whether an unrecorded ``TERMINAL_INFO`` request
            should succeed with an empty payload. ``True`` by default so a
            lifecycle can be exercised without a recording; the payload is empty
            rather than plausible, so nothing downstream acquires a build number
            or a company name that no terminal ever reported.

    Example:
        >>> transport = RecordedTransport(label="capture-2026-08")
        >>> transport.label
        'capture-2026-08'
    """

    def __init__(
        self,
        *,
        responses: Mapping[str, Mapping[str, Any]] | None = None,
        errors: Mapping[str, MT5ErrorRecord] | None = None,
        label: str = "recorded",
        allow_terminal_info: bool = True,
    ) -> None:
        """Construct a replay transport over a recording.

        Args:
            responses: Recorded successful payloads, by request identity.
            errors: Recorded broker failures, by request identity.
            label: The caller's name for this transport.
            allow_terminal_info: Whether an unrecorded ``TERMINAL_INFO`` may
                succeed with an empty payload.
        """
        self._responses = {str(key): dict(value) for key, value in (responses or {}).items()}
        self._errors = dict(errors or {})
        self._label = label.strip() or "recorded"
        self._allow_terminal_info = allow_terminal_info

    @property
    def label(self) -> str:
        """Return the caller's name for this transport.

        Returns:
            The label, stamped on every response this transport produces.
        """
        return self._label

    @property
    def recorded_ids(self) -> tuple[str, ...]:
        """Return every request identity this recording can answer.

        Returns:
            The identities, sorted. Useful for checking that a recording covers
            what a replay is about to ask for, before the replay discovers it
            does not.
        """
        return tuple(sorted(set(self._responses) | set(self._errors)))

    def record(self, request: MT5Request, payload: Mapping[str, Any]) -> str:
        """Add one recorded answer, keyed by the request's identity.

        Args:
            request: The request this answers.
            payload: The payload it should answer with.

        Returns:
            The ``mq-`` identity the answer was filed under, so a caller can
            confirm what they recorded rather than infer it.

        Raises:
            MT5SpecError: If the request's parameters cannot be canonically
                serialised, or the payload cannot.
        """
        request_id = request.request_id
        try:
            self._responses[request_id] = dict(payload)
        except (TypeError, ValueError) as exc:
            message = "a recorded MT5 payload must be a mapping"
            raise MT5SpecError(
                message, context={"request_id": request_id, "found": type(payload).__name__}
            ) from exc
        return request_id

    def record_failure(self, request: MT5Request, error: MT5ErrorRecord) -> str:
        """Add one recorded broker failure, keyed by the request's identity.

        Args:
            request: The request this answers.
            error: What the broker said.

        Returns:
            The ``mq-`` identity the failure was filed under.
        """
        request_id = request.request_id
        self._errors[request_id] = error
        return request_id

    def send(self, request: MT5Request) -> MT5Response:
        """Answer a request from the recording.

        Args:
            request: The operation and its canonical parameters.

        Returns:
            The recorded answer, carrying this request's own identity and
            connection so the identity checks apply to replayed traffic exactly
            as they do to live traffic. A request the recording does not cover
            comes back ``UNAVAILABLE`` with a stated reason - **never** an empty
            success, because an uncovered window and a quiet market must not look
            alike.
        """
        request_id = request.request_id
        recorded_error = self._errors.get(request_id)
        if recorded_error is not None:
            return MT5Response(
                request_id=request_id,
                connection_id=request.context.connection_id,
                status=MT5ResponseStatus.ERROR,
                error=recorded_error,
                transport_label=self._label,
            )
        payload = self._responses.get(request_id)
        if payload is not None:
            return MT5Response(
                request_id=request_id,
                connection_id=request.context.connection_id,
                status=MT5ResponseStatus.OK,
                payload=payload,
                transport_label=self._label,
            )
        if request.operation is MT5Operation.TERMINAL_INFO and self._allow_terminal_info:
            return MT5Response(
                request_id=request_id,
                connection_id=request.context.connection_id,
                status=MT5ResponseStatus.OK,
                payload=_EMPTY_TERMINAL_INFO,
                transport_label=self._label,
            )
        return MT5Response(
            request_id=request_id,
            connection_id=request.context.connection_id,
            status=MT5ResponseStatus.UNAVAILABLE,
            error=MT5ErrorRecord(
                message="this recording holds no answer for that request",
                source="transport",
                detail={"operation": str(request.operation), "request_id": request_id},
            ),
            transport_label=self._label,
        )

    def __repr__(self) -> str:
        """Return a representation naming the recording's size.

        Returns:
            The label and how many answers the recording holds.
        """
        return f"RecordedTransport(label={self._label!r}, recorded={len(self.recorded_ids)})"
