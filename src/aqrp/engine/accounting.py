"""Cash, equity, margin, and the identities that must hold between them.

The engine uses one accounting model, and states it here rather than leaving it
to be inferred from the code:

* **balance** is settled cash. It moves only when profit is realised and when a
  cost is paid. An open position does not touch it.
* **equity** is ``balance + unrealised``. It is what the account is worth right
  now, and it is what the equity curve records.
* **used margin** is the sum over open positions of ``notional / leverage``.
* **free margin** is ``equity - used_margin``: what is available to open more.

At ``leverage = 1.0`` margin equals full notional, so an unleveraged equity
account and a margined futures account are the same arithmetic with a different
divisor. That is why there is one model rather than two, and it is why every
identity below is checked on every update rather than assumed.

**The identities are asserted, not documented.** :meth:`Account.check` runs after
every mutation and raises :class:`~aqrp.engine.errors.AccountingError` at the
event that first breaks one. An accounting drift discovered at the end of a run
is a search through a hundred thousand bars; discovered at the event, it is a
stack trace.

**Costs are tracked separately to the end.** Commission, spread and slippage are
three running totals, not one. A rule that is unprofitable because of commission
and a rule that is unprofitable because of the spread need different fixes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.engine.errors import AccountingError, EngineConfigurationError

if TYPE_CHECKING:
    from datetime import datetime

__all__ = ["Account", "AccountState"]

#: Tolerance for the equity identity, in quote-currency units. Matches
#: `aqrp.domain.portfolio`'s: large enough to absorb the rounding of a long
#: sequence of sums, small enough that a real error cannot hide inside it.
_IDENTITY_TOLERANCE = 1e-6


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountState:
    """An immutable snapshot of the account at one instant.

    What the equity curve is made of. Frozen because a mutable snapshot makes a
    backtest's recorded history depend on when its consumers happened to look
    at it.

    Attributes:
        timestamp: The instant, UTC.
        index: The replay index.
        balance: Settled cash.
        equity: Balance plus unrealised profit.
        unrealised_pnl: Open profit at the marking price.
        realised_pnl: Profit crystallised since inception, gross of commission.
        used_margin: Margin committed to open positions.
        free_margin: Margin available.
        gross_exposure: Total absolute notional held.
        net_exposure: Signed notional held.
        commission_paid: Commission since inception.
        spread_paid: Spread cost since inception.
        slippage_paid: Slippage cost since inception.
        open_positions: How many instruments are held.
        peak_equity: Highest equity reached so far.
        drawdown: Fraction below the peak, in ``[0, 1]``.

    Example:
        >>> from datetime import UTC, datetime
        >>> state = AccountState(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     balance=100_000.0,
        ...     equity=101_000.0,
        ...     unrealised_pnl=1_000.0,
        ...     realised_pnl=0.0,
        ...     used_margin=5_000.0,
        ...     free_margin=96_000.0,
        ...     gross_exposure=100_000.0,
        ...     net_exposure=100_000.0,
        ...     peak_equity=101_000.0,
        ... )
        >>> state.leverage
        0.9900990099009901
        >>> state.total_costs
        0.0
    """

    timestamp: datetime
    index: int
    balance: float
    equity: float
    unrealised_pnl: float
    realised_pnl: float
    used_margin: float
    free_margin: float
    gross_exposure: float = 0.0
    net_exposure: float = 0.0
    commission_paid: float = 0.0
    spread_paid: float = 0.0
    slippage_paid: float = 0.0
    open_positions: int = 0
    peak_equity: float = 0.0
    drawdown: float = 0.0

    @property
    def total_costs(self) -> float:
        """Return every cost paid since inception."""
        return self.commission_paid + self.spread_paid + self.slippage_paid

    @property
    def leverage(self) -> float:
        """Return gross exposure divided by equity, or ``0.0`` when insolvent."""
        if self.equity <= 0:
            return 0.0
        return self.gross_exposure / self.equity

    @property
    def is_solvent(self) -> bool:
        """Return whether equity is above zero.

        An account at or below zero equity has lost more than it had. The engine
        does not stop the run - stopping would hide the rest of the series from
        a researcher who needs to see it - but the result reports the first
        instant it happened.
        """
        return self.equity > 0


class Account:
    """The mutable cash side of the simulated account.

    Owned by the engine and by nothing else. Positions are held by
    :class:`~aqrp.engine.positions.PositionBook`; this holds the money.

    Example:
        >>> account = Account(initial_balance=100_000.0)
        >>> account.charge_commission(25.0)
        >>> account.realise(1_500.0)
        >>> round(account.balance, 2)
        101475.0
        >>> account.equity(unrealised=250.0)
        101725.0
    """

    __slots__ = (
        "_balance",
        "_commission_paid",
        "_initial_balance",
        "_peak_equity",
        "_realised_pnl",
        "_slippage_paid",
        "_spread_paid",
    )

    def __init__(self, *, initial_balance: float) -> None:
        """Open the account.

        Args:
            initial_balance: Starting cash, in the account's currency.

        Raises:
            EngineConfigurationError: If the balance is not a positive, finite
                number. A run starting at zero can never open a position, and a
                run starting at ``nan`` produces an equity curve of ``nan`` that
                looks like a plotting bug.
        """
        if not math.isfinite(initial_balance) or initial_balance <= 0:
            message = "initial balance must be a positive, finite number"
            raise EngineConfigurationError(
                message, context={"initial_balance": repr(initial_balance)}
            )
        self._initial_balance = initial_balance
        self._balance = initial_balance
        self._realised_pnl = 0.0
        self._commission_paid = 0.0
        self._spread_paid = 0.0
        self._slippage_paid = 0.0
        self._peak_equity = initial_balance

    @property
    def initial_balance(self) -> float:
        """Return the balance the run started with."""
        return self._initial_balance

    @property
    def balance(self) -> float:
        """Return settled cash."""
        return self._balance

    @property
    def realised_pnl(self) -> float:
        """Return profit crystallised since inception, gross of commission."""
        return self._realised_pnl

    @property
    def commission_paid(self) -> float:
        """Return commission paid since inception."""
        return self._commission_paid

    @property
    def spread_paid(self) -> float:
        """Return spread cost paid since inception."""
        return self._spread_paid

    @property
    def slippage_paid(self) -> float:
        """Return slippage cost paid since inception."""
        return self._slippage_paid

    @property
    def total_costs(self) -> float:
        """Return every cost paid since inception."""
        return self._commission_paid + self._spread_paid + self._slippage_paid

    @property
    def peak_equity(self) -> float:
        """Return the highest equity marked so far."""
        return self._peak_equity

    def equity(self, *, unrealised: float) -> float:
        """Return balance plus open profit.

        Args:
            unrealised: Open profit at the current marking price.

        Returns:
            The account's present worth.
        """
        return self._balance + unrealised

    def realise(self, amount: float) -> None:
        """Crystallise profit or loss into cash.

        Args:
            amount: The realised amount, signed. Gross of commission, which is
                charged separately so the two are never conflated in the record.

        Raises:
            AccountingError: If the amount is not finite. A ``nan`` here
                propagates into every subsequent equity point, and the run
                produces a curve that is entirely ``nan`` from an event several
                hundred bars earlier.
        """
        _require_finite("realised amount", amount)
        self._balance += amount
        self._realised_pnl += amount

    def charge_commission(self, amount: float) -> None:
        """Deduct commission from cash.

        Args:
            amount: The charge, non-negative.

        Raises:
            AccountingError: If the charge is negative or not finite.
        """
        _require_finite("commission", amount)
        _require_non_negative("commission", amount)
        self._balance -= amount
        self._commission_paid += amount

    def record_price_costs(self, *, spread: float, slippage: float) -> None:
        """Record friction already embedded in a fill price.

        Args:
            spread: Cost of crossing the spread, in quote currency.
            slippage: Cost of the modelled slippage, in quote currency.

        These are *not* deducted from cash. They are already inside the executed
        price and therefore already inside the realised profit; deducting them
        again would charge them twice. Recording them separately is what allows
        a result to say how much of a rule's loss was friction without the
        accounting counting it twice.

        Raises:
            AccountingError: If either is negative or not finite.
        """
        _require_finite("spread cost", spread)
        _require_finite("slippage cost", slippage)
        _require_non_negative("spread cost", spread)
        _require_non_negative("slippage cost", slippage)
        self._spread_paid += spread
        self._slippage_paid += slippage

    def mark(self, *, unrealised: float) -> float:
        """Mark the account and update the running peak.

        Args:
            unrealised: Open profit at the current price.

        Returns:
            Equity after marking.
        """
        equity = self.equity(unrealised=unrealised)
        self._peak_equity = max(self._peak_equity, equity)
        return equity

    def drawdown(self, equity: float) -> float:
        """Return how far below the running peak an equity value sits.

        Args:
            equity: The equity to measure.

        Returns:
            The fraction below the peak, in ``[0, 1]``. ``0.0`` when the peak is
            not positive: an account that has never been worth anything has no
            meaningful drawdown, and dividing by its peak would produce a number
            that looks like one.
        """
        if self._peak_equity <= 0:
            return 0.0
        return max(0.0, (self._peak_equity - equity) / self._peak_equity)

    def snapshot(
        self,
        *,
        timestamp: datetime,
        index: int,
        unrealised: float,
        used_margin: float,
        gross_exposure: float,
        net_exposure: float,
        open_positions: int,
    ) -> AccountState:
        """Take an immutable snapshot and verify the identities.

        Args:
            timestamp: The instant, UTC.
            index: The replay index.
            unrealised: Open profit at the marking price.
            used_margin: Margin committed to open positions.
            gross_exposure: Total absolute notional held.
            net_exposure: Signed notional held.
            open_positions: How many instruments are held.

        Returns:
            The snapshot.

        Raises:
            AccountingError: If an identity does not hold.
        """
        equity = self.mark(unrealised=unrealised)
        state = AccountState(
            timestamp=timestamp,
            index=index,
            balance=self._balance,
            equity=equity,
            unrealised_pnl=unrealised,
            realised_pnl=self._realised_pnl,
            used_margin=used_margin,
            free_margin=equity - used_margin,
            gross_exposure=gross_exposure,
            net_exposure=net_exposure,
            commission_paid=self._commission_paid,
            spread_paid=self._spread_paid,
            slippage_paid=self._slippage_paid,
            open_positions=open_positions,
            peak_equity=self._peak_equity,
            drawdown=self.drawdown(equity),
        )
        self.check(state)
        return state

    def check(self, state: AccountState) -> None:
        """Verify every accounting identity on a snapshot.

        Args:
            state: The snapshot to check.

        Raises:
            AccountingError: If equity is not balance plus unrealised profit, if
                free margin is not equity less used margin, if balance does not
                reconcile with the initial balance plus realised profit less
                commission, or if any figure has become non-finite.
        """
        _assert_close(
            "equity != balance + unrealised",
            state.equity,
            state.balance + state.unrealised_pnl,
            state,
        )
        _assert_close(
            "free margin != equity - used margin",
            state.free_margin,
            state.equity - state.used_margin,
            state,
        )
        _assert_close(
            "balance != initial + realised - commission",
            state.balance,
            self._initial_balance + state.realised_pnl - state.commission_paid,
            state,
        )
        for name, value in (
            ("balance", state.balance),
            ("equity", state.equity),
            ("unrealised_pnl", state.unrealised_pnl),
            ("used_margin", state.used_margin),
        ):
            if not math.isfinite(value):
                message = "an account figure is not a finite number"
                raise AccountingError(
                    message,
                    context={
                        "field": name,
                        "value": repr(value),
                        "index": state.index,
                        "timestamp": state.timestamp.isoformat(),
                    },
                )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"Account(balance={self._balance:.2f}, realised={self._realised_pnl:.2f}, "
            f"costs={self.total_costs:.2f})"
        )


def _assert_close(what: str, left: float, right: float, state: AccountState) -> None:
    """Raise when two figures that must be equal are not.

    Args:
        what: Description of the identity, for the message.
        left: The recorded figure.
        right: The independently computed figure.
        state: The snapshot, for the error context.

    Raises:
        AccountingError: If the two differ beyond the tolerance.
    """
    difference = abs(left - right)
    scale = max(1.0, abs(left), abs(right))
    if difference > _IDENTITY_TOLERANCE * scale:
        message = f"accounting identity violated: {what}"
        raise AccountingError(
            message,
            context={
                "index": state.index,
                "timestamp": state.timestamp.isoformat(),
                "recorded": left,
                "computed": right,
                "difference": difference,
                "tolerance": _IDENTITY_TOLERANCE * scale,
            },
        )


def _require_finite(name: str, value: float) -> None:
    """Refuse a non-finite accounting amount.

    Args:
        name: The amount's name, for the message.
        value: The supplied value.

    Raises:
        AccountingError: If the value is ``nan`` or infinite.
    """
    if not math.isfinite(value):
        message = "accounting amounts must be finite"
        raise AccountingError(message, context={"amount": name, "value": repr(value)})


def _require_non_negative(name: str, value: float) -> None:
    """Refuse a negative cost.

    Args:
        name: The amount's name, for the message.
        value: The supplied value.

    Raises:
        AccountingError: If the value is negative. A negative cost is a credit,
            and a cost model that credits the account is the one bug that makes
            every strategy look profitable.
    """
    if value < 0:
        message = "costs cannot be negative"
        raise AccountingError(message, context={"amount": name, "value": value})
