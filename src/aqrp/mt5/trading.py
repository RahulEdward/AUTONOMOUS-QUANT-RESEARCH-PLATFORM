"""Trade requests, broker answers, and the receipt that keeps them apart.

This is where guarantees 10 through 17 are realised, and it is the most
consequential module in the package: everywhere else a mistake produces a wrong
record, and here it produces a wrong position.

**Six records, and the reason there are six.**

:class:`MT5TradeRequest`
    What the caller asked for. Every field arrives from the caller - the volume,
    the price, the stop, the target, the fill policy. Module 030 computes none of
    them. There is no ``from_signal``, no ``for_risk``, no ``with_atr_stop``: the
    only constructor is one that takes what somebody supplied.

:class:`MT5TradeResponse`
    What the terminal said, normalised but not interpreted. The retcode is the
    broker's own integer, the comment is the broker's own text, and both survive
    verbatim into every record downstream.

:class:`TradeResult`
    What actually executed, when something did. Its own type because the
    *executed* price and volume must never share a field with the *requested*
    ones - guarantees 11 and 12. A single ``price`` field is how slippage
    silently disappears.

:class:`TradeRejection`
    What the broker refused, and why. Its own type because guarantee 10 says a
    rejection is never an execution, and the surest way to honour that is for a
    rejection to be a different *shape* rather than a flag on the same one.

:class:`TradeError`
    A round trip that did not produce an answer - a timeout, a dropped
    connection, a payload nobody could read. Its own type because of guarantee
    16: the honest content of this record is *we do not know whether the order
    exists*, and no field on it may suggest otherwise.

:class:`ExecutionReceipt`
    The one value the rest of AQRP receives. It holds the request, the response,
    and exactly one of the three outcomes above, and it refuses at construction to
    hold a combination that could not have happened.

**Duplicate detection, and its honest limits.** A request carries an
``idempotency_key``. Where the terminal supports it - capability
:data:`~aqrp.mt5.enums.MT5Capability.IDEMPOTENCY_TOKEN` - the key is carried onto
the order as a magic number or comment, and a receipt can be matched back to it.
Where the terminal does not, the key still fixes the *request identity*, so a
caller can tell that they are about to send something they have already sent.
What it cannot do is make MetaTrader itself reject a duplicate: MetaTrader has no
idempotent order-send. That limit is real, is recorded in ``docs/MT5.md``, and is
not papered over here with a retry that would create the very duplicate it claims
to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.mt5.enums import (
    MT5FillPolicy,
    MT5OrderKind,
    MT5RejectionKind,
    MT5ResponseStatus,
    MT5TradeAction,
    MT5TradeOutcome,
)
from aqrp.mt5.errors import MT5SpecError, MT5TradeError
from aqrp.mt5.guard import check_execution_is_not_invented
from aqrp.mt5.identity import receipt_identity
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
    "ExecutionReceipt",
    "MT5TradeRequest",
    "MT5TradeResponse",
    "TradeError",
    "TradeRejection",
    "TradeResult",
]

#: MetaTrader's "request completed" retcode. Recorded here as data because the
#: adapter must classify an outcome, and looked up rather than assumed: the
#: broker's own number stays on every record regardless of what this maps it to.
RETCODE_DONE: Final[int] = 10009

#: MetaTrader's "request completed partially" retcode. Its own member of the
#: outcome vocabulary, never folded into DONE.
RETCODE_DONE_PARTIAL: Final[int] = 10010

#: MetaTrader's "order placed" retcode - accepted and working, nothing executed.
RETCODE_PLACED: Final[int] = 10008

#: The rejection retcodes this build can classify, mapped onto the platform's own
#: vocabulary. A retcode absent from this table is classified ``OTHER`` and kept
#: verbatim; the classification never replaces the number.
_REJECTION_KINDS: Final[dict[int, MT5RejectionKind]] = {
    10004: MT5RejectionKind.PRICE_CHANGED,  # requote
    10006: MT5RejectionKind.INVALID_REQUEST,  # request rejected
    10007: MT5RejectionKind.INVALID_REQUEST,  # cancelled by trader
    10013: MT5RejectionKind.INVALID_REQUEST,  # invalid request
    10014: MT5RejectionKind.INVALID_VOLUME,
    10015: MT5RejectionKind.INVALID_STOPS,  # invalid price
    10016: MT5RejectionKind.INVALID_STOPS,
    10017: MT5RejectionKind.TRADE_DISABLED,
    10018: MT5RejectionKind.MARKET_CLOSED,
    10019: MT5RejectionKind.INSUFFICIENT_FUNDS,
    10020: MT5RejectionKind.PRICE_CHANGED,
    10021: MT5RejectionKind.PRICE_CHANGED,  # no quotes to process
    10024: MT5RejectionKind.LIMIT_REACHED,  # too many requests
    10026: MT5RejectionKind.TRADE_DISABLED,  # autotrading disabled by server
    10027: MT5RejectionKind.TRADE_DISABLED,  # autotrading disabled by client
    10031: MT5RejectionKind.CONNECTION,
    10033: MT5RejectionKind.LIMIT_REACHED,  # pending order limit
    10034: MT5RejectionKind.LIMIT_REACHED,  # volume limit
}


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5TradeRequest:
    """What a caller asked a terminal to do. Every field is the caller's.

    Module 030 executes only caller-supplied requests. It never decides what to
    trade, how much, or where a stop belongs - so this record has no constructor
    that derives anything, and the values on it travel to the broker exactly as
    they arrived.

    Attributes:
        action: Open, modify, close or close-all. Transport operations, all four.
        symbol: The broker's spelling. Required except for ``CLOSE_ALL``.
        volume: The size requested, in lots. **The caller's number.**
        kind: The order type, for an open.
        price: The price requested. Kept because guarantee 11 requires the
            requested price to remain separate from the executed one, and this is
            the field the difference is measured from.
        stop_loss: The server-side stop, **exactly as supplied**. Transported,
            never computed. ``None`` means the caller wants none, and this layer
            will not supply one.
        take_profit: The server-side target, on the same terms.
        deviation: The slippage tolerance in points the caller permits.
        fill_policy: What the broker should do with an unfillable remainder. The
            caller's choice; this layer has no default opinion because "give me
            what you have" and "all or nothing" produce different strategies.
        position_ticket: The position to modify or close.
        order_ticket: The order to modify or cancel.
        magic: The expert identifier to stamp on the order.
        comment: The comment to stamp on the order.
        idempotency_key: The caller's de-duplication token. Fixes the request
            identity, and is carried onto the order where the terminal supports
            it. See this module's docstring for what it can and cannot do.
        expiration: An expiry the caller supplied for a pending order.
        parameters: Anything else the transport needs.

    Raises:
        MT5SpecError: If the request is not one that could be sent - a
            non-positive volume, an open with no symbol, a close with no ticket.

    Example:
        >>> request = MT5TradeRequest(
        ...     action=MT5TradeAction.OPEN,
        ...     symbol="EURUSD",
        ...     volume=0.1,
        ...     kind=MT5OrderKind.BUY,
        ...     price=1.0850,
        ...     stop_loss=1.0800,
        ... )
        >>> request.stop_loss
        1.08
        >>> request.requires_symbol
        True
    """

    action: MT5TradeAction
    symbol: str = ""
    volume: float | None = None
    kind: MT5OrderKind | None = None
    price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    deviation: int | None = None
    fill_policy: MT5FillPolicy | None = None
    position_ticket: int | None = None
    order_ticket: int | None = None
    magic: int | None = None
    comment: str = ""
    idempotency_key: str = ""
    expiration: datetime | None = None
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a request the broker could not act on.

        Raises:
            MT5SpecError: If a required field for the declared action is absent,
                or the volume is not positive. Refused here rather than at the
                broker so that a malformed request never acquires a request
                identity and never appears in a duplicate check.
        """
        object.__setattr__(self, "symbol", self.symbol.strip())
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(self, "idempotency_key", self.idempotency_key.strip())
        object.__setattr__(self, "parameters", sorted_mapping(dict(self.parameters)))
        if self.volume is not None and self.volume <= 0:
            message = "an MT5 trade request's volume must be positive"
            raise MT5SpecError(message, context={"action": str(self.action), "volume": self.volume})
        if self.requires_symbol and not self.symbol:
            message = "an MT5 trade request of this action must name a symbol"
            raise MT5SpecError(message, context={"action": str(self.action)})
        if self.action is MT5TradeAction.OPEN:
            if self.kind is None:
                message = "an MT5 open request must state an order kind"
                raise MT5SpecError(message, context={"symbol": self.symbol})
            if self.volume is None:
                message = "an MT5 open request must state a volume"
                raise MT5SpecError(message, context={"symbol": self.symbol})
        if self.action is MT5TradeAction.CLOSE and self.position_ticket is None:
            message = "an MT5 close request must name the position to close"
            raise MT5SpecError(message, context={"symbol": self.symbol})
        if self.action is MT5TradeAction.MODIFY and (
            self.position_ticket is None and self.order_ticket is None
        ):
            message = "an MT5 modify request must name a position or an order"
            raise MT5SpecError(message, context={"symbol": self.symbol})

    @property
    def requires_symbol(self) -> bool:
        """Return whether this action needs a symbol.

        Returns:
            ``True`` for everything but ``CLOSE_ALL``, which is deliberately not
            scoped to a symbol here: a close-all that quietly meant "all in this
            symbol" would be the most dangerous ambiguity in the package.
        """
        return self.action is not MT5TradeAction.CLOSE_ALL

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this request.

        Returns:
            The request, schema-stamped. Every caller-supplied value is present,
            including the stops, so the record shows what was asked for rather
            than what the broker made of it.
        """
        return stamp(
            {
                "action": str(self.action),
                "symbol": self.symbol,
                "volume": self.volume,
                "kind": None if self.kind is None else str(self.kind),
                "price": self.price,
                "stop_loss": self.stop_loss,
                "take_profit": self.take_profit,
                "deviation": self.deviation,
                "fill_policy": None if self.fill_policy is None else str(self.fill_policy),
                "position_ticket": self.position_ticket,
                "order_ticket": self.order_ticket,
                "magic": self.magic,
                "comment": self.comment,
                "idempotency_key": self.idempotency_key,
                "expiration": (
                    None if self.expiration is None else timestamp_to_text(self.expiration)
                ),
                "parameters": dict(self.parameters),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5TradeRequest:
        """Rebuild a request from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The request.

        Raises:
            MT5SpecError: If the schema version is unsupported, an enumeration
                value is not one this build knows, or a required field is absent.
        """
        read_schema_version(payload, record="mt5 trade request")
        kind_text = field_str(payload, "kind")
        policy_text = field_str(payload, "fill_policy")
        return cls(
            action=_action(field_str(payload, "action")),
            symbol=field_str(payload, "symbol"),
            volume=field_number(payload, "volume"),
            kind=None if not kind_text else _order_kind(kind_text),
            price=field_number(payload, "price"),
            stop_loss=field_number(payload, "stop_loss"),
            take_profit=field_number(payload, "take_profit"),
            deviation=field_int(payload, "deviation"),
            fill_policy=None if not policy_text else _fill_policy(policy_text),
            position_ticket=field_int(payload, "position_ticket"),
            order_ticket=field_int(payload, "order_ticket"),
            magic=field_int(payload, "magic"),
            comment=field_str(payload, "comment"),
            idempotency_key=field_str(payload, "idempotency_key"),
            parameters=field_mapping(payload, "parameters"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5TradeResponse:
    """What the terminal said, normalised and not interpreted.

    A faithful rendering of MetaTrader's ``OrderSendResult``. Everything the
    broker supplied is here, under a readable name, with its own value intact.

    Attributes:
        retcode: The broker's own return code. **Verbatim**, always, including
            codes this build has never seen.
        comment: The broker's own comment on the result, verbatim. Often the only
            human-readable statement of why something was refused.
        deal_ticket: The deal the broker created, if any.
        order_ticket: The order the broker created, if any.
        volume: The volume the broker reports it dealt.
        price: The price the broker reports it dealt at.
        bid: The bid the broker quoted at the moment of the request.
        ask: The ask it quoted.
        request_id: The terminal's own request identifier, where it supplies one.
        retcode_external: The external system's return code, for exchange-routed
            orders.
        status: How the transport round trip ended, which is a different question
            from what the broker said.
        raw: The unmapped payload, kept whole. A response this build parses
            imperfectly is still a response somebody can read.

    Example:
        >>> response = MT5TradeResponse(retcode=10009, volume=0.1, price=1.0851)
        >>> response.retcode
        10009
    """

    retcode: int | None = None
    comment: str = ""
    deal_ticket: int | None = None
    order_ticket: int | None = None
    volume: float | None = None
    price: float | None = None
    bid: float | None = None
    ask: float | None = None
    request_id: int | None = None
    retcode_external: int | None = None
    status: MT5ResponseStatus = MT5ResponseStatus.OK
    raw: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the comment and sort the raw payload."""
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(self, "raw", sorted_mapping(dict(self.raw)))

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this answer.

        Returns:
            The answer, schema-stamped, with the raw payload retained.
        """
        return stamp(
            {
                "retcode": self.retcode,
                "comment": self.comment,
                "deal_ticket": self.deal_ticket,
                "order_ticket": self.order_ticket,
                "volume": self.volume,
                "price": self.price,
                "bid": self.bid,
                "ask": self.ask,
                "request_id": self.request_id,
                "retcode_external": self.retcode_external,
                "status": str(self.status),
                "raw": dict(self.raw),
            }
        )

    @classmethod
    def from_terminal(
        cls, payload: Mapping[str, Any], *, status: MT5ResponseStatus = MT5ResponseStatus.OK
    ) -> MT5TradeResponse:
        """Normalise a terminal ``order_send`` payload.

        Args:
            payload: The terminal's fields.
            status: How the round trip ended.

        Returns:
            The answer, with MetaTrader's field names mapped onto this record's
            and the whole payload retained in :attr:`raw`.
        """
        return cls(
            retcode=field_int(payload, "retcode"),
            comment=field_str(payload, "comment"),
            deal_ticket=field_int(payload, "deal"),
            order_ticket=field_int(payload, "order"),
            volume=field_number(payload, "volume"),
            price=field_number(payload, "price"),
            bid=field_number(payload, "bid"),
            ask=field_number(payload, "ask"),
            request_id=field_int(payload, "request_id"),
            retcode_external=field_int(payload, "retcode_external"),
            status=status,
            raw=payload,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeResult:
    """What actually executed. Separate from what was requested, always.

    Attributes:
        executed_volume: The volume the broker executed. Never the requested one.
        executed_price: The price it executed at. Never the requested one.
        order_ticket: The order the broker created.
        deal_ticket: The deal it created.
        position_ticket: The position it affected.
        broker_comment: The broker's own text on the result.

    Raises:
        MT5TradeError: If the executed volume is not positive. A "result" with no
            volume is not a result; it is a placement or a refusal, and both have
            their own representation.

    Example:
        >>> result = TradeResult(executed_volume=0.05, executed_price=1.0852)
        >>> result.executed_volume
        0.05
    """

    executed_volume: float
    executed_price: float | None = None
    order_ticket: int | None = None
    deal_ticket: int | None = None
    position_ticket: int | None = None
    broker_comment: str = ""

    def __post_init__(self) -> None:
        """Refuse a result with no execution in it.

        Raises:
            MT5TradeError: If the executed volume is not positive.
        """
        object.__setattr__(self, "broker_comment", self.broker_comment.strip())
        if self.executed_volume <= 0:
            message = "an MT5 trade result carries no executed volume"
            raise MT5TradeError(message, context={"executed_volume": self.executed_volume})

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this execution.

        Returns:
            The execution, with all three tickets as separate fields.
        """
        return {
            "executed_volume": self.executed_volume,
            "executed_price": self.executed_price,
            "order_ticket": self.order_ticket,
            "deal_ticket": self.deal_ticket,
            "position_ticket": self.position_ticket,
            "broker_comment": self.broker_comment,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeRejection:
    """What the broker refused, and why - in the broker's own words.

    Attributes:
        retcode: The broker's return code. Verbatim.
        kind: This platform's classification of it. Laid alongside the number,
            never in place of it, so a retcode this build has never seen is
            recorded as ``OTHER`` and still stored exactly.
        reason: The broker's own comment, verbatim.
        detail: Anything else the broker supplied.

    Raises:
        MT5TradeError: If the rejection states neither a retcode nor a reason - a
            refusal nobody can explain is a refusal nobody can act on.

    Example:
        >>> rejection = TradeRejection.from_retcode(10019, reason="Not enough money")
        >>> rejection.kind
        <MT5RejectionKind.INSUFFICIENT_FUNDS: 'insufficient_funds'>
        >>> TradeRejection.from_retcode(99999).kind
        <MT5RejectionKind.OTHER: 'other'>
    """

    retcode: int | None = None
    kind: MT5RejectionKind = MT5RejectionKind.OTHER
    reason: str = ""
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a rejection that explains nothing.

        Raises:
            MT5TradeError: If neither a retcode nor a reason is present.
        """
        object.__setattr__(self, "reason", self.reason.strip())
        object.__setattr__(self, "detail", sorted_mapping(dict(self.detail)))
        if self.retcode is None and not self.reason:
            message = "an MT5 trade rejection states neither a retcode nor a reason"
            raise MT5TradeError(message, context={"kind": str(self.kind)})

    @classmethod
    def from_retcode(
        cls, retcode: int | None, *, reason: str = "", detail: Mapping[str, Any] | None = None
    ) -> TradeRejection:
        """Build a rejection, classifying the retcode without replacing it.

        Args:
            retcode: The broker's return code.
            reason: The broker's comment.
            detail: Anything else the broker supplied.

        Returns:
            The rejection. A retcode this build does not know is classified
            ``OTHER`` and kept: an unfamiliar number forced into a familiar
            bucket is worse than an honest "other", because somebody would act
            on the wrong remedy.

        Raises:
            MT5TradeError: If neither a retcode nor a reason is present.
        """
        kind = (
            MT5RejectionKind.OTHER
            if retcode is None
            else _REJECTION_KINDS.get(retcode, MT5RejectionKind.OTHER)
        )
        return cls(retcode=retcode, kind=kind, reason=reason, detail=dict(detail or {}))

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this refusal.

        Returns:
            The refusal, with the broker's number and this platform's
            classification as separate fields.
        """
        return {
            "retcode": self.retcode,
            "kind": str(self.kind),
            "reason": self.reason,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeError:
    """A round trip that produced no answer. The outcome is *unknown*.

    Guarantee 16 lives in this type. A timeout on an order send does not mean the
    order failed and does not mean it succeeded: the request may have reached the
    broker, may have executed, and may have done so after this side gave up
    waiting. So there is no ``executed`` field here to fill in, no ``succeeded``
    flag to set false, and nothing on this record that a caller could read as a
    statement about the position.

    Attributes:
        status: Which kind of non-answer it was - timeout, unavailable,
            malformed.
        detail: What is known about the failure. Usually the transport's own
            message; never a claim about the order.
        code: A transport-level code, where there is one.

    Raises:
        MT5TradeError: If the status is ``OK``, which would make this record a
            contradiction.

    Example:
        >>> error = TradeError(status=MT5ResponseStatus.TIMEOUT, detail="deadline expired")
        >>> error.outcome_is_unknown
        True
    """

    status: MT5ResponseStatus
    detail: str = ""
    code: int | None = None

    def __post_init__(self) -> None:
        """Refuse an error record that claims success.

        Raises:
            MT5TradeError: If the status is ``OK``.
        """
        object.__setattr__(self, "detail", self.detail.strip())
        if self.status is MT5ResponseStatus.OK:
            message = "an MT5 trade error cannot carry a successful status"
            raise MT5TradeError(message, context={"detail": self.detail})

    @property
    def outcome_is_unknown(self) -> bool:
        """Return whether the order's fate is genuinely unknown.

        Returns:
            ``True`` for a timeout and for an unreachable terminal, because in
            both cases the request may have reached the broker. ``False`` only
            for a malformed answer, where something *did* come back and the
            failure is this side's inability to read it - which still leaves the
            order's fate open, but for a reason a caller can investigate by
            reading the raw payload.
        """
        return self.status in (MT5ResponseStatus.TIMEOUT, MT5ResponseStatus.UNAVAILABLE)

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this non-answer.

        Returns:
            The record. Deliberately small: there is little to say, and saying
            more would be inventing it.
        """
        return {"status": str(self.status), "detail": self.detail, "code": self.code}


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionReceipt:
    """The one record the rest of AQRP receives for a trade request.

    Holds the request, the broker's answer, and exactly one of
    :class:`TradeResult`, :class:`TradeRejection` and :class:`TradeError` - and
    refuses at construction to hold a combination that could not have happened.

    Attributes:
        request: What was asked for, in full.
        response: What the terminal said, verbatim.
        outcome: This platform's classification.
        result: What executed, when something did.
        rejection: What the broker refused, when it did.
        error: The non-answer, when there was one.
        connection_id: The session this went through.
        request_id: The transport request identity - the same string a duplicate
            submission of the same request would derive.
        submitted_at: When the request was sent. Metadata; reaches no digest.
        settled_at: When the answer came back. Metadata; reaches no digest.
        broker_time_raw: The broker's own timestamp integer for the execution,
            where it supplied one. Preserved exactly.

    Raises:
        MT5TradeError: If the receipt contradicts itself - a rejection with an
            execution, a fill with no numbers, a "partial" that is not partial,
            or an unknown outcome that claims to know something.

    Example:
        >>> request = MT5TradeRequest(
        ...     action=MT5TradeAction.OPEN,
        ...     symbol="EURUSD",
        ...     volume=1.0,
        ...     kind=MT5OrderKind.BUY,
        ...     price=1.0850,
        ... )
        >>> receipt = ExecutionReceipt(
        ...     request=request,
        ...     response=MT5TradeResponse(retcode=10010, volume=0.4, price=1.0853),
        ...     outcome=MT5TradeOutcome.PARTIALLY_FILLED,
        ...     result=TradeResult(executed_volume=0.4, executed_price=1.0853),
        ... )
        >>> receipt.requested_volume, receipt.executed_volume
        (1.0, 0.4)
        >>> receipt.unfilled_volume
        0.6
        >>> receipt.slippage
        0.00029999999999996696
    """

    request: MT5TradeRequest
    response: MT5TradeResponse
    outcome: MT5TradeOutcome
    result: TradeResult | None = None
    rejection: TradeRejection | None = None
    error: TradeError | None = None
    connection_id: str = ""
    request_id: str = ""
    submitted_at: datetime | None = None
    settled_at: datetime | None = None
    broker_time_raw: int | None = None

    def __post_init__(self) -> None:
        """Refuse a receipt that could not describe a real round trip.

        Runs :func:`~aqrp.mt5.guard.check_execution_is_not_invented`, which is
        where guarantees 10 to 16 are enforced, and additionally checks that the
        outcome and the attached record agree in *shape*: a rejected outcome must
        carry a rejection, a filled one must carry a result, an unknown one must
        carry an error.

        Raises:
            MT5TradeError: If the outcome and the attached records disagree, or
                the execution figures contradict the outcome.
        """
        attached = sum(
            1 for record in (self.result, self.rejection, self.error) if record is not None
        )
        if attached > 1:
            message = "an MT5 execution receipt carries more than one outcome record"
            raise MT5TradeError(
                message,
                context={
                    "outcome": str(self.outcome),
                    "has_result": self.result is not None,
                    "has_rejection": self.rejection is not None,
                    "has_error": self.error is not None,
                },
            )
        self._check_shape()
        check_execution_is_not_invented(
            outcome=self.outcome,
            requested_volume=self.requested_volume,
            executed_volume=self.executed_volume,
            executed_price=self.executed_price,
            retcode=self.response.retcode,
            rejection_reason="" if self.rejection is None else self.rejection.reason,
        )

    def _check_shape(self) -> None:
        """Refuse an outcome whose attached record is the wrong kind.

        Raises:
            MT5TradeError: If the outcome and the attached record disagree.
        """
        expected: dict[MT5TradeOutcome, str] = {
            MT5TradeOutcome.FILLED: "result",
            MT5TradeOutcome.PARTIALLY_FILLED: "result",
            MT5TradeOutcome.REJECTED: "rejection",
            MT5TradeOutcome.UNKNOWN: "error",
        }
        needed = expected.get(self.outcome)
        if needed is None:
            return
        present = {
            "result": self.result is not None,
            "rejection": self.rejection is not None,
            "error": self.error is not None,
        }
        if not present[needed]:
            message = "an MT5 execution receipt's outcome has no matching record attached"
            raise MT5TradeError(
                message,
                context={"outcome": str(self.outcome), "expected_record": needed, **present},
            )

    @property
    def requested_volume(self) -> float:
        """Return the volume the caller asked for.

        Returns:
            The request's volume, or ``0.0`` when the action carries none - a
            modify, for instance. Separate from :attr:`executed_volume` by
            construction; guarantee 12.
        """
        return 0.0 if self.request.volume is None else self.request.volume

    @property
    def executed_volume(self) -> float | None:
        """Return the volume the broker executed.

        Returns:
            The executed volume, or ``None`` when nothing executed **or nothing
            is known**. The two are told apart by :attr:`outcome`, never by this
            field defaulting to zero.
        """
        return None if self.result is None else self.result.executed_volume

    @property
    def executed_price(self) -> float | None:
        """Return the price the broker executed at.

        Returns:
            The executed price, or ``None``. Never the requested price:
            guarantee 11 exists because a receipt that substituted one for the
            other would report zero slippage on every trade.
        """
        return None if self.result is None else self.result.executed_price

    @property
    def unfilled_volume(self) -> float | None:
        """Return how much of the request did not execute.

        Returns:
            ``requested - executed``, or ``None`` when nothing is known about the
            execution. Guarantee 13: a partial fill's remainder is a number a
            caller can read, not something they have to infer.
        """
        executed = self.executed_volume
        return None if executed is None else self.requested_volume - executed

    @property
    def slippage(self) -> float | None:
        """Return the difference between the executed and requested prices.

        Returns:
            ``executed - requested``, or ``None`` when either is absent. Signed
            and not made absolute: the direction is the information, and its
            interpretation - favourable or not - depends on the side, which is a
            judgement this layer does not make.
        """
        if self.executed_price is None or self.request.price is None:
            return None
        return self.executed_price - self.request.price

    @property
    def is_executed(self) -> bool:
        """Return whether anything executed at all.

        Returns:
            ``True`` for a full or partial fill and for nothing else. In
            particular a ``PLACED`` order is not executed, and neither is an
            ``UNKNOWN`` one.
        """
        return self.outcome in (MT5TradeOutcome.FILLED, MT5TradeOutcome.PARTIALLY_FILLED)

    @property
    def receipt_id(self) -> str:
        """Return this receipt's ``mr-`` identity.

        Returns:
            The identifier, derived from the request identity, the outcome, the
            broker's retcode and the executed figures. No clock reaches it, so
            two records of the same execution agree.

        Raises:
            MT5SpecError: If the payload cannot be canonically serialised.
        """
        return receipt_identity(
            request_id=self.request_id,
            outcome=str(self.outcome),
            retcode=self.response.retcode,
            executed={
                "volume": self.executed_volume,
                "price": self.executed_price,
                "order_ticket": None if self.result is None else self.result.order_ticket,
                "deal_ticket": None if self.result is None else self.result.deal_ticket,
                "position_ticket": None if self.result is None else self.result.position_ticket,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this receipt.

        Returns:
            The receipt, schema-stamped, with the request and the execution as
            separate documents so a reader can compare what was asked for against
            what happened without doing arithmetic.
        """
        return stamp(
            {
                "request": self.request.to_dict(),
                "response": self.response.to_dict(),
                "outcome": str(self.outcome),
                "result": None if self.result is None else self.result.to_dict(),
                "rejection": None if self.rejection is None else self.rejection.to_dict(),
                "error": None if self.error is None else self.error.to_dict(),
                "connection_id": self.connection_id,
                "request_id": self.request_id,
                "requested_volume": self.requested_volume,
                "executed_volume": self.executed_volume,
                "unfilled_volume": self.unfilled_volume,
                "requested_price": self.request.price,
                "executed_price": self.executed_price,
                "slippage": self.slippage,
                "broker_time_raw": self.broker_time_raw,
                "submitted_at": (
                    None if self.submitted_at is None else timestamp_to_text(self.submitted_at)
                ),
                "settled_at": (
                    None if self.settled_at is None else timestamp_to_text(self.settled_at)
                ),
                "receipt_id": self.receipt_id,
            }
        )


def _action(text: str) -> MT5TradeAction:
    """Parse a stored trade action.

    Args:
        text: The stored value.

    Returns:
        The action.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5TradeAction(text)
    except ValueError as exc:
        message = "a stored MT5 trade action is not known to this build"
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


def _fill_policy(text: str) -> MT5FillPolicy:
    """Parse a stored fill policy.

    Args:
        text: The stored value.

    Returns:
        The policy.

    Raises:
        MT5SpecError: If the value is unknown to this build.
    """
    try:
        return MT5FillPolicy(text)
    except ValueError as exc:
        message = "a stored MT5 fill policy is not known to this build"
        raise MT5SpecError(message, context={"found": text}) from exc
