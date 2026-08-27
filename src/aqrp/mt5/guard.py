"""The boundary, enforced by a machine rather than promised by a docstring.

Module 030 connects, fetches and transports. It never decides what to trade, how
much of it, or where a stop belongs. Every other file in this package is written
to honour that; this one checks it, at four moments.

**At construction, on every account reading.**
:func:`check_value_is_not_invented` refuses a balance, an equity or a margin
whose number and status disagree. Guarantee 9 in code: an equity that could not
be read must not render as ``0.00``, because a reader scanning an account panel
cannot tell a real zero from a failed call, and one of those two means the
account is empty.

**At construction, on every execution receipt.**
:func:`check_execution_is_not_invented` is where guarantees 10 through 16 live.
A rejection may not carry an executed volume. A fill may not be missing one. A
partial fill must actually be partial. A timeout may not claim an outcome. This
is the single most consequential check in the package: every other failure here
produces a wrong record, and this one produces a wrong *position*.

**At construction, on every market-data delivery.**
:func:`check_data_is_not_fabricated` refuses a response that failed and carries
rows anyway (guarantee 15), and a batch whose declared coverage contradicts what
it holds. A connection failure must never become market data.

**At import time, on demand.** :func:`verify_no_decision_surface` walks this
package's public names - every export, and every public member of every exported
class - and refuses any that claims a capability it must not have. It is what
makes guarantee 19 testable rather than aspirational: it fails if somebody adds
``size_position`` or ``compute_stop_loss`` here in two years' time.

**Why this package has its own guard.** :mod:`aqrp.monitoring` and
:mod:`aqrp.benchmarking` each have one, and the three are separate for the reason
recorded in Module 029's: a shared guard would have to reach across a layer
boundary at runtime through ``importlib``, invisibly to the static checker. Three
guards, each walking its own package, is the honest arrangement.

**What is forbidden here, and why each one.**

*Generating a signal, choosing an instrument, deciding a direction.* The
connector executes exactly the request it was handed. A connector that could
decide would be a strategy with terminal access and no record of its reasoning.

*Sizing a trade.* Volume arrives from the caller. A connector that computed a
volume from free margin would be a risk model, and the risk model already exists
in Module 015, where it can be asked what limit it applied.

*Inventing a stop or a target.* Server-side stop-loss and take-profit values are
transported exactly as supplied - see :class:`~aqrp.mt5.trading.MT5TradeRequest`,
which carries them and never computes them. A connector that derived a stop from
an ATR would be making the single decision that most changes a strategy's return
distribution, in the one layer nobody audits.

*Martingales, grids, trailing stops.* Named explicitly because each is a *loop*
that lives naturally at the connector - "the last one lost, send double" needs
nothing but a terminal and a memory of the previous fill. Naming them here means
adding one fails a check rather than merely disappointing a reviewer.

*Retrying in a way that changes trading semantics.* There is no retry in this
package. A re-sent order is a second order until the broker says otherwise, and
the caller who re-sends is the one who must reason about that - which is why
:class:`~aqrp.mt5.transport.MT5Request` carries an idempotency key rather than a
retry count.

*Ranking, scoring, selecting a best.* The platform-wide prohibition, which
applies here too: a "best broker" or a "healthiest connection" is a verdict.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.mt5.enums import MT5RangeCoverage, MT5ResponseStatus, MT5TradeOutcome, ValueStatus
from aqrp.mt5.errors import (
    ForbiddenCapabilityError,
    MT5DataError,
    MT5IdentityMismatchError,
    MT5TradeError,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "DECISION_LAYER",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "check_data_is_not_fabricated",
    "check_execution_is_not_invented",
    "check_identity_matches",
    "check_value_is_not_invented",
    "verify_no_decision_surface",
]

#: Where a trading decision belongs, named as a constant so that every refusal
#: can point somewhere rather than merely saying no.
DECISION_LAYER: Final[str] = (
    "the strategy framework (Module 016) for what to trade, the portfolio and "
    "risk layer (Module 015) for how much, and the caller for when"
)

#: Every capability this package refuses to have, as a trader sees them.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "generating a signal or deciding what to trade",
    "sizing a trade, or deriving a volume from account state",
    "inventing a stop-loss or take-profit the caller did not supply",
    "running a martingale, a grid, or a trailing-stop loop",
    "retrying a trade request in a way that changes trading semantics",
    "filling, resampling or interpolating missing market data",
    "rewriting a broker timestamp without recording the transformation",
    "reporting a rejected, timed-out or unknown request as executed",
    "ranking or scoring brokers, symbols, connections or results",
    "searching, optimising or tuning anything",
)

#: Name fragments that claim a forbidden capability. Checked against this
#: package's own public surface by :func:`verify_no_decision_surface`.
#:
#: Deliberately blunt, and chosen not to collide with the vocabulary this package
#: legitimately uses. ``SymbolResolver.select`` puts a symbol into Market Watch
#: at the caller's instruction and is not matched; ``select_best_symbol`` would
#: be. ``MT5Order`` is a record of something a broker holds and is not matched;
#: ``generate_order`` would be.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "auto_size",
    "auto_trade",
    "backtest",
    "_best",
    "best_",
    "calculate_sl",
    "calculate_stop",
    "calculate_tp",
    "choose_",
    "decide_",
    "derive_stop",
    "evolve",
    "forecast",
    "generate_",
    "grid_",
    "hedge_rule",
    "leaderboard",
    "martingale",
    "optimis",
    "optimiz",
    "pick_best",
    "position_size",
    "predict",
    "size_order",
    "size_position",
    "size_trade",
    "rank_",
    "_rank_",
    "recommend",
    "risk_limit",
    "score_",
    "_score",
    "select_best",
    "should_trade",
    "signal",
    "sizing",
    "strategy",
    "sweep",
    "trailing_stop",
    "tune_",
    "winner",
)


def check_value_is_not_invented(
    *,
    status: ValueStatus,
    amount: float | None,
    reason: str,
    name: str,
) -> ValueStatus:
    """Refuse an account reading that disagrees with its own status.

    Args:
        status: What the reading claims about itself.
        amount: The number, if any.
        reason: Why there is no number.
        name: What the reading is called, for the error message.

    Returns:
        The status, unchanged, so a caller can use this inline.

    Raises:
        MT5DataError: If an absent reading carries a number, an observed one
            carries none, or an absence states no reason.

    Example:
        >>> check_value_is_not_invented(
        ...     status=ValueStatus.OBSERVED, amount=1000.0, reason="", name="balance"
        ... )
        <ValueStatus.OBSERVED: 'observed'>
    """
    if status is ValueStatus.OBSERVED:
        if amount is None:
            message = "an MT5 account reading is declared observed and carries no number"
            raise MT5DataError(message, context={"name": name, "status": str(status)})
        return status
    if amount is not None:
        message = "an MT5 account reading carries a number its status says it has not"
        raise MT5DataError(
            message,
            context={
                "name": name,
                "status": str(status),
                "amount": amount,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    if not reason.strip():
        message = "an MT5 account reading is absent and states no reason"
        raise MT5DataError(message, context={"name": name, "status": str(status)})
    return status


def check_execution_is_not_invented(
    *,
    outcome: MT5TradeOutcome,
    requested_volume: float,
    executed_volume: float | None,
    executed_price: float | None,
    retcode: int | None,
    rejection_reason: str,
) -> MT5TradeOutcome:
    """Refuse an execution record that contradicts what it claims happened.

    Guarantees 10 through 16, in one function. Called from
    :class:`~aqrp.mt5.trading.ExecutionReceipt`'s constructor, so no receipt in
    the platform can exist without having passed it.

    Args:
        outcome: This platform's classification of how the request ended.
        requested_volume: What the caller asked for.
        executed_volume: What the broker actually executed, or ``None`` when
            nothing did or nothing is known.
        executed_price: The price it executed at, or ``None``.
        retcode: The broker's own return code, preserved verbatim.
        rejection_reason: The broker's stated reason, for a refusal.

    Returns:
        The outcome, unchanged, so a caller can use this inline.

    Raises:
        MT5TradeError: If the record is internally impossible - a rejection with
            an executed volume, a fill with none, a "partial" fill that is not
            partial, or a timeout claiming to know anything at all.

    Example:
        >>> check_execution_is_not_invented(
        ...     outcome=MT5TradeOutcome.FILLED,
        ...     requested_volume=1.0,
        ...     executed_volume=1.0,
        ...     executed_price=1.085,
        ...     retcode=10009,
        ...     rejection_reason="",
        ... )
        <MT5TradeOutcome.FILLED: 'filled'>
    """
    context = {
        "outcome": str(outcome),
        "requested_volume": requested_volume,
        "executed_volume": executed_volume,
        "retcode": retcode,
        "forbidden": list(FORBIDDEN_CAPABILITIES),
    }
    if outcome is MT5TradeOutcome.UNKNOWN:
        # Guarantee 16. A deadline that expired tells you nothing about whether
        # the order exists, and a record that pretended otherwise would be the
        # input to a duplicate submission.
        if executed_volume is not None or executed_price is not None:
            message = "an MT5 request whose outcome is unknown carries execution figures"
            raise MT5TradeError(message, context=context)
        return outcome
    if outcome in (MT5TradeOutcome.REJECTED, MT5TradeOutcome.CANCELLED):
        _check_refusal_executed_nothing(
            outcome=outcome,
            executed_volume=executed_volume,
            executed_price=executed_price,
            retcode=retcode,
            rejection_reason=rejection_reason,
            context=context,
        )
        return outcome
    if outcome in (MT5TradeOutcome.PLACED, MT5TradeOutcome.MODIFIED):
        if executed_volume:
            message = "an MT5 request that only placed or modified carries an executed volume"
            raise MT5TradeError(message, context=context)
        return outcome
    _check_fill_agrees_with_its_volumes(
        outcome=outcome,
        requested_volume=requested_volume,
        executed_volume=executed_volume,
        executed_price=executed_price,
        context=context,
    )
    return outcome


def _check_refusal_executed_nothing(
    *,
    outcome: MT5TradeOutcome,
    executed_volume: float | None,
    executed_price: float | None,
    retcode: int | None,
    rejection_reason: str,
    context: dict[str, Any],
) -> None:
    """Refuse a refusal that carries an execution. Guarantee 10.

    Args:
        outcome: ``REJECTED`` or ``CANCELLED``.
        executed_volume: What the record claims executed.
        executed_price: The price it claims.
        retcode: The broker's return code.
        rejection_reason: The broker's stated reason.
        context: The error context assembled by the caller.

    Raises:
        MT5TradeError: If the refusal carries execution figures, or a rejection
            explains itself with neither a retcode nor a reason.
    """
    if executed_volume:
        message = "an MT5 request that was refused carries an executed volume"
        raise MT5TradeError(message, context=context)
    if executed_price is not None:
        message = "an MT5 request that was refused carries an executed price"
        raise MT5TradeError(message, context=context)
    if outcome is MT5TradeOutcome.REJECTED and not rejection_reason.strip() and retcode is None:
        message = "an MT5 rejection states neither a broker retcode nor a reason"
        raise MT5TradeError(message, context=context)


def _check_fill_agrees_with_its_volumes(
    *,
    outcome: MT5TradeOutcome,
    requested_volume: float,
    executed_volume: float | None,
    executed_price: float | None,
    context: dict[str, Any],
) -> None:
    """Refuse a fill whose numbers contradict its classification.

    Guarantees 12 and 13. The requested and executed volumes are separate fields
    precisely so a shortfall is visible, and the classification has to agree with
    them: a "filled" record that executed less than it asked for is a partial
    fill wearing the wrong name, and every position derived from it is wrong.

    Args:
        outcome: ``FILLED`` or ``PARTIALLY_FILLED``.
        requested_volume: What the caller asked for.
        executed_volume: What executed.
        executed_price: The price it executed at.
        context: The error context assembled by the caller.

    Raises:
        MT5TradeError: If the figures are absent, impossible, or disagree with
            the declared outcome.
    """
    if executed_volume is None or executed_price is None:
        message = "an MT5 request declared executed carries no executed price or volume"
        raise MT5TradeError(message, context=context)
    if executed_volume <= 0:
        message = "an MT5 request declared executed carries a non-positive executed volume"
        raise MT5TradeError(message, context=context)
    if executed_volume > requested_volume:
        message = "an MT5 request executed more volume than was requested"
        raise MT5TradeError(message, context=context)
    if outcome is MT5TradeOutcome.PARTIALLY_FILLED and executed_volume >= requested_volume:
        message = "an MT5 request declared partially filled executed its full volume"
        raise MT5TradeError(message, context=context)
    if outcome is MT5TradeOutcome.FILLED and executed_volume < requested_volume:
        message = (
            "an MT5 request declared filled executed less than requested; a shortfall is "
            "a partial fill and must be recorded as one"
        )
        raise MT5TradeError(message, context=context)


def check_data_is_not_fabricated(
    *,
    status: MT5ResponseStatus,
    coverage: MT5RangeCoverage,
    row_count: int,
    subject: str,
) -> MT5RangeCoverage:
    """Refuse a market-data delivery that a failed call could not have produced.

    Guarantee 15: a connection failure cannot be converted into market data. The
    check is small and the failure it prevents is not - a batch that arrived with
    a dropped connection and a plausible-looking set of bars is indistinguishable
    downstream from one that arrived normally.

    Args:
        status: How the underlying transport round trip ended.
        coverage: How the returned range relates to the requested one.
        row_count: How many bars or ticks the delivery holds.
        subject: What is being built, for the error message.

    Returns:
        The coverage, unchanged, so a caller can use this inline.

    Raises:
        MT5DataError: If a failed call carries rows, if a successful call
            declares ``NOT_RETURNED``, or if a non-empty delivery declares
            ``EMPTY``.

    Example:
        >>> check_data_is_not_fabricated(
        ...     status=MT5ResponseStatus.TIMEOUT,
        ...     coverage=MT5RangeCoverage.NOT_RETURNED,
        ...     row_count=0,
        ...     subject="a bar batch",
        ... )
        <MT5RangeCoverage.NOT_RETURNED: 'not_returned'>
    """
    context = {
        "subject": subject,
        "status": str(status),
        "coverage": str(coverage),
        "row_count": row_count,
        "forbidden": list(FORBIDDEN_CAPABILITIES),
    }
    if status is not MT5ResponseStatus.OK:
        if row_count:
            message = f"{subject} carries rows although the call that produced it failed"
            raise MT5DataError(message, context=context)
        if coverage is not MT5RangeCoverage.NOT_RETURNED:
            message = (
                f"{subject} came from a failed call and must declare NOT_RETURNED; an "
                "empty answer from a working broker is a different fact from no answer"
            )
            raise MT5DataError(message, context=context)
        return coverage
    if coverage is MT5RangeCoverage.NOT_RETURNED:
        message = f"{subject} declares NOT_RETURNED although its call succeeded"
        raise MT5DataError(message, context=context)
    if coverage is MT5RangeCoverage.EMPTY and row_count:
        message = f"{subject} declares itself empty and holds rows"
        raise MT5DataError(message, context=context)
    if coverage is not MT5RangeCoverage.EMPTY and not row_count:
        message = f"{subject} holds no rows and does not declare itself empty"
        raise MT5DataError(message, context=context)
    return coverage


def check_identity_matches(
    *,
    expected_connection_id: str,
    actual_connection_id: str,
    expected_request_id: str,
    actual_request_id: str,
) -> None:
    """Refuse a response that does not belong to the request that asked for it.

    Guarantee 4 and guarantee 5. With two connectors open against two brokers -
    a routine arrangement - the failure that must never be silent is one
    account's state being read as the other's.

    Args:
        expected_connection_id: The connection the request was issued on.
        actual_connection_id: The connection the response claims.
        expected_request_id: The request that was sent.
        actual_request_id: The request the response claims to answer.

    Raises:
        MT5IdentityMismatchError: If either pair disagrees.

    Example:
        >>> check_identity_matches(
        ...     expected_connection_id="mc-1",
        ...     actual_connection_id="mc-1",
        ...     expected_request_id="mq-1",
        ...     actual_request_id="mq-1",
        ... )
    """
    if expected_connection_id != actual_connection_id:
        message = "an MT5 response was produced by a different connection than the request"
        raise MT5IdentityMismatchError(
            message,
            context={
                "expected_connection_id": expected_connection_id,
                "actual_connection_id": actual_connection_id,
            },
        )
    if expected_request_id != actual_request_id:
        message = "an MT5 response answers a different request than the one sent"
        raise MT5IdentityMismatchError(
            message,
            context={
                "expected_request_id": expected_request_id,
                "actual_request_id": actual_request_id,
            },
        )


def verify_no_decision_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this package if it has grown a name that claims to decide.

    Walks :mod:`aqrp.mt5`'s public surface and checks every exported name - and
    every public member of every exported class - against
    :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which
            is what a caller wants; supplied explicitly by anything proving the
            check can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_decision_surface()
        >>> len(inspected) > 50
        True
        >>> verify_no_decision_surface(["position_size_from_equity"])
        Traceback (most recent call last):
        ...
        aqrp.mt5.errors.ForbiddenCapabilityError: this package exposes a name...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 030 "
                    "does not have; connecting to a broker is not deciding what to trade"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "decision_belongs_to": DECISION_LAYER,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, members included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its
        public members too, because a forbidden capability is at least as likely
        to arrive as ``MT5Adapter.size_position`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import. This is
    # self-inspection - the package reading its own public surface - and a static
    # `import aqrp.mt5` here would make `guard` depend on the package `__init__`
    # that imports `guard`, which is a real cycle.
    package: Any = importlib.import_module("aqrp.mt5")
    found: set[str] = set()
    for name in getattr(package, "__all__", ()):
        found.add(name)
        value = getattr(package, name, None)
        if inspect.isclass(value):
            found.update(
                f"{name}.{member}"
                for member, _ in inspect.getmembers(value)
                if not member.startswith("_")
            )
    return found
