"""The book of record, and the gate in front of it.

:class:`PortfolioEngine` is a fold over an ordered event stream. Fills move
positions and cash; marks move unrealised profit, equity, exposure, drawdown and
the risk state; the state and the limits together decide what the next order is
allowed to do. That is the whole object, and everything it reports is derived
from events it has already seen.

The order of operations is fixed, and is the reason the pipeline is safe::

    ORDER INTENT
        │
        ▼
    evaluate()          risk is decided against the PROJECTED portfolio
        │
        ├── rejected ──▶ RiskDecision recorded, nothing changes
        ▼
    approved ──▶ Module 014 execution ──▶ FILL
                                            │
                                            ▼
                                    apply(FillEvent)     positions and cash move
                                            │
                                            ▼
                                    apply(MarkEvent)     equity, exposure, state

**Nothing moves the portfolio except a fill.** An order that was approved and
never filled changes nothing here. That is not a detail: a portfolio updated
from submissions would report exposure it does not have, and every limit checked
against it would be checked against a position that never existed.

**Accounting is Module 013's, reused rather than reimplemented.**
:class:`~aqrp.engine.accounting.Account` holds the cash, and its three
identities are asserted by the same code that asserts them inside a backtest.
What this module adds is the vocabulary above it - available and used capital,
portfolio value - and the things the engine deliberately does not model:
instrument groups, currencies, trading days, and a risk state.

**Cash that did not come from trading is kept separate.** Module 013's identity
is ``balance = initial + realised - commission``, and it is exact because a
backtest has no deposits. A live account does, so a deposit is tracked as
external cash and the identity becomes ``balance = initial + realised -
commission + external``. It is never folded into realised profit, which would
make a deposit look like a winning trade to every statistic downstream.

**The snapshot is built on demand and cached.** A fill invalidates it; reading
it rebuilds it. A run of a hundred thousand fills that never asks for a snapshot
pays for none of them, and a caller that asks after every fill sees state that
is never stale. The alternative - building eagerly on every event - makes the
common case pay for the rare one.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from aqrp.engine.accounting import Account
from aqrp.portfolio.correlation import ReturnWindow, portfolio_risk
from aqrp.portfolio.daily import DailyRiskTracker
from aqrp.portfolio.decision import RiskAuditTrail, RiskDecision, RuleResult
from aqrp.portfolio.drawdown import DrawdownTracker
from aqrp.portfolio.enums import OrderDirection, RiskState, RuleSeverity
from aqrp.portfolio.errors import PortfolioIntegrityError
from aqrp.portfolio.events import CashEvent, EventStream, FillEvent, MarkEvent
from aqrp.portfolio.exposure import compute_exposure
from aqrp.portfolio.margin import compute_margin
from aqrp.portfolio.positions import PositionView, build_book
from aqrp.portfolio.projection import Commitments, project
from aqrp.portfolio.rules import build_rules
from aqrp.portfolio.snapshot import PortfolioSnapshot
from aqrp.portfolio.state import assess

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

    from aqrp.domain.positions import Trade
    from aqrp.engine.positions import EnginePosition
    from aqrp.portfolio.config import PortfolioConfig
    from aqrp.portfolio.events import PortfolioEvent
    from aqrp.portfolio.orders import ProposedOrder
    from aqrp.portfolio.state import StateAssessment

__all__ = ["PORTFOLIO_VERSION", "PortfolioEngine"]

#: The portfolio's own version, part of its fingerprint. Bumped when a change
#: here could alter a risk decision or a reported figure: a new rule, a changed
#: default, a corrected identity. Two portfolios under different versions are
#: not comparable even when everything else matches.
PORTFOLIO_VERSION = "1.0.0"


@dataclass(frozen=True, slots=True, kw_only=True)
class _Marks:
    """The prices the portfolio was last valued at, and when.

    Attributes:
        prices: Price per symbol.
        timestamp: The instant, UTC.
        index: The replay index, ``-1`` before the first event.
    """

    prices: dict[str, float]
    timestamp: datetime
    index: int


class PortfolioEngine:
    """Positions, capital, risk state and the decision gate, over one stream.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.config import PortfolioConfig, RiskLimits
        >>> from aqrp.portfolio.metadata import InstrumentRegistry
        >>> from aqrp.portfolio.orders import ProposedOrder
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> start = datetime(2026, 1, 1, tzinfo=UTC)
        >>> engine = PortfolioEngine(
        ...     PortfolioConfig(
        ...         initial_capital=100_000.0,
        ...         instruments=InstrumentRegistry.from_specs({"ES": spec}),
        ...         limits=RiskLimits(max_gross_exposure=3.0),
        ...     ),
        ...     started_at=start,
        ... )
        >>> order = ProposedOrder(
        ...     order_id="o1",
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     price=5000.0,
        ...     spec=spec,
        ...     timestamp=start,
        ... )
        >>> engine.evaluate(order).approved
        True
        >>> engine.apply(
        ...     FillEvent(
        ...         fill_id="f1",
        ...         order_id="o1",
        ...         symbol="ES",
        ...         side=Side.BUY,
        ...         quantity=1.0,
        ...         price=5000.0,
        ...         reference_price=5000.0,
        ...         timestamp=start,
        ...         index=0,
        ...         commission=2.0,
        ...     )
        ... )
        >>> snapshot = engine.mark(MarkEvent(timestamp=start, index=0, prices={"ES": 5010.0}))
        >>> snapshot.unrealised_pnl
        500.0
        >>> round(snapshot.equity, 2)
        100498.0
        >>> engine.state
        <RiskState.WARNING: 'warning'>
        >>> engine.assessment.warnings
        ('max_gross_exposure',)
        >>> second = engine.evaluate(order)
        >>> second.approved
        False
        >>> second.breached_rule
        'max_gross_exposure'
    """

    __slots__ = (
        "_account",
        "_assessment",
        "_audit",
        "_book",
        "_config",
        "_daily",
        "_drawdown",
        "_external_cash",
        "_history",
        "_marks",
        "_returns",
        "_snapshot",
        "_snapshots",
        "_stale",
        "_started_at",
        "_stream",
        "_trades",
    )

    def __init__(
        self,
        config: PortfolioConfig,
        *,
        started_at: datetime,
        audit_retain: int | None = None,
        history: int | None = None,
    ) -> None:
        """Open the portfolio.

        Args:
            config: The policies and limits in force.
            started_at: When the run begins, UTC. The first trading day and the
                drawdown's opening peak are both taken from it.
            audit_retain: How many risk decisions to keep, ``None`` for all. The
                decision *counts* are exact whatever is retained.
            history: How many snapshots to keep, ``None`` to keep only the
                latest. A ten-million bar run holding every snapshot holds every
                position record with it.
        """
        self._config = config
        self._started_at = started_at
        self._account = Account(initial_balance=config.initial_capital)
        self._book = build_book(str(config.position_model))
        self._stream = EventStream()
        self._trades: list[Trade] = []
        self._external_cash = 0.0
        self._drawdown = DrawdownTracker(initial_equity=config.initial_capital, at=started_at)
        self._daily = DailyRiskTracker(
            day=config.trading_day, initial_equity=config.initial_capital, at=started_at
        )
        self._returns = config.correlation if isinstance(config.correlation, ReturnWindow) else None
        self._audit = RiskAuditTrail(retain=audit_retain)
        self._marks = _Marks(prices={}, timestamp=started_at, index=-1)
        self._history = history
        self._snapshots: list[PortfolioSnapshot] = []
        self._snapshot = PortfolioSnapshot(timestamp=started_at, index=-1)
        self._assessment = assess(self._snapshot, config.limits)
        self._stale = True

    # -- identity --------------------------------------------------------------

    @property
    def config(self) -> PortfolioConfig:
        """Return the policies and limits in force."""
        return self._config

    @property
    def state(self) -> RiskState:
        """Return what the portfolio currently permits."""
        self._refresh()
        return self._assessment.state

    @property
    def assessment(self) -> StateAssessment:
        """Return the state and the limits that produced it."""
        self._refresh()
        return self._assessment

    @property
    def audit(self) -> RiskAuditTrail:
        """Return every risk decision made so far."""
        return self._audit

    @property
    def events(self) -> EventStream:
        """Return the event stream applied so far."""
        return self._stream

    @property
    def equity(self) -> float:
        """Return account worth at the last marking prices.

        Computed directly from the account and the book rather than from a
        snapshot, so a caller polling it in a loop does not pay for a snapshot
        it is not going to read.
        """
        return (
            self._account.balance
            + self._external_cash
            + self._book.unrealised(prices=self._marks.prices)
        )

    def open_positions(self) -> tuple[PositionView, ...]:
        """Return an immutable record of every open position or leg."""
        return self.snapshot().positions

    def raw_positions(self) -> tuple[EnginePosition, ...]:
        """Return the book's own mutable positions, in book order.

        Returns:
            The positions. Offered for reconciliation against Module 013's book,
            which holds the same objects - and *not* for a study to read, which
            should use :meth:`open_positions` and get values that do not change
            underneath it.
        """
        return self._book.positions()

    def trades(self) -> tuple[Trade, ...]:
        """Return every completed round trip, in the order they closed."""
        return tuple(self._trades)

    def snapshots(self) -> tuple[PortfolioSnapshot, ...]:
        """Return the retained snapshots, oldest first.

        Returns:
            The snapshots, empty when the engine was built without a history.
        """
        return tuple(self._snapshots)

    def fingerprint(self) -> dict[str, Any]:
        """Return everything that could change a figure or a decision.

        Returns:
            A JSON-serialisable mapping. Two portfolios whose fingerprints match
            and whose event streams match must produce identical state; two
            whose fingerprints differ are not comparable.
        """
        return {
            "portfolio_version": PORTFOLIO_VERSION,
            "started_at": self._started_at.isoformat(),
            "config": self._config.fingerprint(),
        }

    # -- events ----------------------------------------------------------------

    def apply(self, event: PortfolioEvent) -> None:
        """Apply one event, whatever kind it is.

        Args:
            event: The fill, mark or cash movement.

        Raises:
            PortfolioIntegrityError: If the event is out of order, repeats an
                identifier already applied, or names an instrument the portfolio
                was not told about.
        """
        if isinstance(event, FillEvent):
            self.apply_fill(event)
        elif isinstance(event, MarkEvent):
            self.mark(event)
        else:
            self.apply_cash(event)

    def replay(self, events: Iterable[PortfolioEvent]) -> PortfolioSnapshot:
        """Apply a whole stream in order.

        Args:
            events: The events, in the order they occurred.

        Returns:
            The snapshot after the last one.
        """
        for event in events:
            self.apply(event)
        return self.snapshot()

    def apply_fill(self, event: FillEvent) -> None:
        """Move the positions and the cash for one executed leg.

        Args:
            event: The leg.

        Raises:
            PortfolioIntegrityError: If the fill is stale, duplicated, or names
                an undeclared instrument.

        The order inside is Module 013's, so the two agree exactly: costs are
        charged first, then the book moves, then realised profit is credited. A
        leg that meets an opposing position closes it and opens the remainder in
        the new direction, producing a completed trade for the closed part.
        """
        self._stream.add(event)
        metadata = self._config.instruments.require(event.symbol)
        self._account.charge_commission(event.commission)
        self._account.record_price_costs(spread=event.spread_cost, slippage=event.slippage_cost)
        for closed in self._book.apply(event, metadata.spec):
            self._account.realise(closed.realised_cash)
            self._trades.append(closed.trade)
        self._marks = replace(
            self._marks,
            prices={**self._marks.prices, event.symbol: event.price},
            timestamp=event.timestamp,
            index=event.index,
        )
        self._stale = True

    def apply_cash(self, event: CashEvent) -> None:
        """Record money entering or leaving the account other than by trading.

        Args:
            event: The movement.

        Raises:
            PortfolioIntegrityError: If the movement is stale or duplicated.
        """
        self._stream.add(event)
        self._external_cash += event.amount
        self._marks = replace(self._marks, timestamp=event.timestamp, index=event.index)
        self._stale = True

    def mark(self, event: MarkEvent) -> PortfolioSnapshot:
        """Re-value the book at a set of prices and re-assess the risk state.

        Args:
            event: The prices and the instant.

        Returns:
            The snapshot, frozen.

        Raises:
            PortfolioIntegrityError: If the mark is stale, or if an accounting
                identity no longer holds.

        The equity that reaches the drawdown and daily trackers is computed
        before the snapshot is built, and the snapshot then reports what those
        trackers were told - so a snapshot's drawdown is always the drawdown of
        its own equity, never of the previous mark's.
        """
        self._stream.add(event)
        self._marks = _Marks(
            prices={**self._marks.prices, **dict(event.prices)},
            timestamp=event.timestamp,
            index=event.index,
        )
        if self._returns is not None:
            self._returns.observe(prices=self._marks.prices, at=event.timestamp)

        equity = self.equity
        self._drawdown.observe(equity=equity, at=event.timestamp)
        self._daily.observe(equity=equity, at=event.timestamp)
        self._stale = True

        snapshot = self.snapshot()
        snapshot.check()
        if self._history is not None:
            if len(self._snapshots) >= self._history:
                self._snapshots.pop(0)
            self._snapshots.append(snapshot)
        return snapshot

    # -- risk ------------------------------------------------------------------

    def evaluate(
        self, order: ProposedOrder, *, commitments: Commitments | None = None
    ) -> RiskDecision:
        """Decide whether one order may proceed, and record why.

        Args:
            order: The proposal.
            commitments: What working orders have already committed, when the
                caller knows. A caller holding orders that have been approved
                and have not yet filled must supply this: only a fill moves the
                portfolio, so without it five orders submitted on one bar each
                pass a limit on their own and breach it together once they all
                fill. ``None`` - the default - is correct for a caller holding
                no orders.

        Returns:
            The decision, with every rule that was evaluated and - when it was
            refused - the rule that refused it, the current value, the projected
            value and the configured limit.

        The portfolio is **not** moved. Approving an order is a statement about
        what would be permitted, not a claim that it happened; only a fill moves
        the book.
        """
        snapshot = self.snapshot()
        projection = project(order, snapshot=snapshot, config=self._config, commitments=commitments)
        results: list[RuleResult] = []

        state_result = self._state_gate(projection.direction)
        results.append(state_result)
        rejection = None if state_result.passed else state_result

        for rule in build_rules(self._config.limits):
            result = rule.evaluate(projection)
            results.append(result)
            if rejection is None and not result.passed:
                rejection = result

        decision = RiskDecision(
            order_id=order.order_id,
            symbol=order.symbol,
            timestamp=order.timestamp,
            approved=rejection is None,
            direction=projection.direction,
            state=self._assessment.state,
            results=tuple(results),
            rejection=rejection,
            reason="" if rejection is None else _explain(rejection),
            snapshot=snapshot,
            order=order.to_dict(),
            projection={
                **projection.to_dict(),
                "commitments": None if commitments is None else commitments.to_dict(),
            },
        )
        self._audit.record(decision)
        return decision

    def _state_gate(self, direction: OrderDirection) -> RuleResult:
        """Return whether the portfolio's state permits an order at all.

        Args:
            direction: What the order does to risk.

        Returns:
            The result. Evaluated before every other rule and recorded like one,
            so a decision made under a halt names the halt as its cause rather
            than whichever limit happened to be checked first.
        """
        state = self._assessment.state
        permitted = state.permits(
            direction, reducing_when_halted=self._config.limits.allow_reducing_when_halted
        )
        breached = f" ({', '.join(self._assessment.breached)})" if self._assessment.breached else ""
        return RuleResult(
            rule="risk_state",
            passed=permitted,
            severity=RuleSeverity.HALT if state is RiskState.HALTED else RuleSeverity.RESTRICT,
            unit="state",
            current=float(state.rank),
            projected=float(state.rank),
            limit=float(RiskState.WARNING.rank),
            detail=f"portfolio is {state}{breached}",
        )

    # -- snapshot construction -------------------------------------------------

    def snapshot(self) -> PortfolioSnapshot:
        """Return the portfolio's current state, frozen.

        Returns:
            The snapshot, rebuilt if an event has arrived since the last one was
            taken and returned from the cache otherwise. Two calls with no event
            between them return the same object.
        """
        self._refresh()
        return self._snapshot

    def _refresh(self) -> None:
        """Rebuild the cached snapshot and state assessment, if stale."""
        if not self._stale:
            return
        snapshot = self._build_snapshot()
        self._assessment = assess(snapshot, self._config.limits)
        self._snapshot = replace(
            snapshot,
            risk_state=self._assessment.state,
            breached=self._assessment.breached,
            warnings=self._assessment.warnings,
        )
        self._stale = False

    def _build_snapshot(self) -> PortfolioSnapshot:
        """Return the portfolio's state, without its risk assessment.

        Returns:
            The snapshot. The account's own identities are asserted on the way
            through by :meth:`~aqrp.engine.accounting.Account.snapshot`, which
            is Module 013's check running unchanged.
        """
        prices = self._marks.prices
        positions = self._book.positions()
        unrealised = self._book.unrealised(prices=prices)
        raw = self._book.instrument_exposure(prices=prices)
        account = self._account.snapshot(
            timestamp=self._marks.timestamp,
            index=max(self._marks.index, 0),
            unrealised=unrealised,
            used_margin=self._book.used_margin(prices=prices),
            gross_exposure=sum(abs(value) for value in raw.values()),
            net_exposure=sum(raw.values()),
            open_positions=len(self._book),
        )
        equity = account.equity + self._external_cash

        exposure = compute_exposure(
            positions,
            prices=prices,
            registry=self._config.instruments,
            valuation=self._config.valuation,
            equity=equity,
            at=self._marks.timestamp,
        )
        margin = compute_margin(
            positions,
            prices=prices,
            model=self._config.margin,
            equity=equity,
            currency=self._config.currency,
        )
        weights = (
            {symbol: value / equity for symbol, value in exposure.by_instrument.items()}
            if equity > 0
            else {}
        )
        return PortfolioSnapshot(
            timestamp=self._marks.timestamp,
            index=self._marks.index,
            currency=self._config.currency,
            position_model=self._book.model,
            initial_capital=self._config.initial_capital,
            balance=account.balance + self._external_cash,
            equity=equity,
            realised_pnl=account.realised_pnl,
            unrealised_pnl=unrealised,
            external_cash=self._external_cash,
            commission_paid=account.commission_paid,
            spread_paid=account.spread_paid,
            slippage_paid=account.slippage_paid,
            positions=self._views(prices),
            exposure=exposure,
            margin=margin,
            drawdown=self._drawdown.report(),
            daily=self._daily.report(),
            portfolio_risk=portfolio_risk(weights=weights, source=self._config.correlation),
            prices=tuple(sorted(prices.items())),
        )

    def _views(self, prices: Mapping[str, float]) -> tuple[PositionView, ...]:
        """Return an immutable record of every open position.

        Args:
            prices: Marking price per symbol.

        Returns:
            The views, in book order.

        Raises:
            PortfolioIntegrityError: If the book's identifiers and positions
                disagree in length, which would silently mislabel every position
                after the first mismatch.
        """
        identifiers = self._book.position_ids()
        positions = self._book.positions()
        if len(identifiers) != len(positions):  # pragma: no cover - both come from one book
            message = "the position book returned mismatched identifiers and positions"
            raise PortfolioIntegrityError(
                message, context={"identifiers": len(identifiers), "positions": len(positions)}
            )
        views: list[PositionView] = []
        for identifier, position in zip(identifiers, positions, strict=True):
            metadata = self._config.instruments.require(position.symbol)
            price = prices.get(position.symbol, position.average_entry_price)
            notional = position.notional(price)
            updated = self._book.updated_at(position.symbol) or position.entry_time
            views.append(
                PositionView(
                    position_id=identifier,
                    symbol=position.symbol,
                    side=position.side,
                    quantity=position.quantity,
                    average_entry_price=position.average_entry_price,
                    average_reference_price=position.average_reference_price,
                    cost_basis=position.average_entry_price
                    * position.quantity
                    * position.spec.contract_size,
                    market_value=notional,
                    exposure=notional * position.side.sign,
                    unrealised_pnl=position.unrealised_pnl(price),
                    realised_pnl=position.realised_pnl,
                    opened_at=position.entry_time,
                    updated_at=updated,
                    holding_duration=self._marks.timestamp - position.entry_time,
                    marking_price=price,
                    contract_size=position.spec.contract_size,
                    currency=metadata.currency,
                    group=metadata.group,
                    asset_class=metadata.asset_class,
                    domain=position.to_domain(),
                    stop_loss=position.effective_stop(),
                    take_profit=position.take_profit,
                )
            )
        return tuple(views)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"PortfolioEngine(equity={self.equity:.2f}, positions={len(self._book)}, "
            f"state={self._assessment.state})"
        )


def _explain(result: RuleResult) -> str:
    """Return a sentence naming why an order was refused.

    Args:
        result: The rule that refused it.

    Returns:
        The explanation, carrying the rule, the projected value and the limit -
        so a reader of the audit trail does not have to open the rule's record
        to learn how far past the limit the order was.
    """
    if not result.measurable:
        return f"{result.rule} could not be evaluated: {result.detail}"
    if result.rule == "risk_state":
        return f"the portfolio refuses this order: {result.detail}"
    return (
        f"{result.rule} would be breached: {result.projected:.6g} against a limit of "
        f"{result.limit:.6g} ({result.unit})"
    )
