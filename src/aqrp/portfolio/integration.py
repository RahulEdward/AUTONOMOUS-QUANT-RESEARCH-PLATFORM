"""Attaching the portfolio to a Module 013 run, and rebuilding one afterwards.

Two paths exist, and they answer different questions.

**In-run.** :class:`PortfolioRiskControl` is attached to a
:class:`~aqrp.engine.request.BacktestRequest` twice - once as a risk control, so
every order passes through the portfolio's limits before it can be submitted,
and once as an observer, so the portfolio's book is moved by every fill the
engine settles. The two roles are one object because they must share one
portfolio: a gate that read a different book from the one the fills moved would
be enforcing limits against a portfolio that does not exist.

**After the run.** :func:`portfolio_from_result` replays a finished result's
fill ledger into a fresh portfolio. Nothing is enforced - the run is over - and
everything is measured: exposure, concentration, groups, currencies, daily loss,
drawdown, and the state the portfolio would have been in. This is the audit
path, and it works on a result produced before the portfolio existed.

**The two agree.** A run with the control attached and a replay of that run's
fills produce the same positions, the same realised profit and the same equity,
which is asserted by the integration tests rather than asserted here.

Known limitation, stated rather than worked around: Module 013's
:class:`~aqrp.engine.specs.RiskContext` carries no stop loss. The stop-based
limits - ``max_order_risk`` and ``max_portfolio_risk`` - therefore cannot be
evaluated for an order inside a run, and :class:`PortfolioRiskControl` refuses
to be built with either configured rather than silently passing every order
through a limit it cannot measure. They are fully enforceable on the standalone
path, where the caller supplies a :class:`~aqrp.portfolio.orders.ProposedOrder`
that carries its stop.
"""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING, Any

from aqrp.engine.enums import RejectionReason
from aqrp.portfolio.config import PortfolioConfig
from aqrp.portfolio.engine import PortfolioEngine
from aqrp.portfolio.errors import RiskConfigurationError
from aqrp.portfolio.events import FillEvent, MarkEvent
from aqrp.portfolio.metadata import InstrumentRegistry
from aqrp.portfolio.orders import ProposedOrder
from aqrp.portfolio.projection import Commitments

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.engine.accounting import AccountState
    from aqrp.engine.orders import Fill
    from aqrp.engine.result import BacktestResult
    from aqrp.engine.specs import RiskContext, TradingSpec
    from aqrp.portfolio.decision import RiskDecision
    from aqrp.portfolio.snapshot import PortfolioSnapshot

__all__ = ["PortfolioRiskControl", "portfolio_from_result", "registry_from_result"]

#: The limits that cannot be evaluated from Module 013's risk context, because
#: the context carries no stop loss. Named here so the refusal to build points
#: at the exact reason rather than at "unsupported".
_STOP_BASED_LIMITS = ("max_order_risk", "max_portfolio_risk")


class PortfolioRiskControl:
    """One portfolio, wired into a run as both its risk gate and its observer.

    Satisfies Module 013's :class:`~aqrp.engine.protocols.RiskControl` and its
    :class:`~aqrp.engine.protocols.PortfolioObserver` at once.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.config import PortfolioConfig, RiskLimits
        >>> from aqrp.portfolio.metadata import InstrumentRegistry
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> control = PortfolioRiskControl(
        ...     PortfolioConfig(
        ...         initial_capital=100_000.0,
        ...         instruments=InstrumentRegistry.from_specs({"ES": spec}),
        ...         limits=RiskLimits(max_leverage=2.0),
        ...     ),
        ...     started_at=datetime(2026, 1, 1, tzinfo=UTC),
        ... )
        >>> control.name
        'portfolio_risk'
        >>> control.fingerprint()["control"]
        'portfolio_risk'
    """

    __slots__ = (
        "_pending",
        "_pending_gross",
        "_pending_net",
        "_portfolio",
        "_sequence",
        "_strategy_id",
    )

    def __init__(
        self,
        config: PortfolioConfig,
        *,
        started_at: datetime,
        audit_retain: int | None = None,
        strategy_id: str = "",
    ) -> None:
        """Build the control and the portfolio behind it.

        Args:
            config: The policies and limits in force.
            started_at: When the run begins, UTC.
            audit_retain: How many risk decisions to keep, ``None`` for all.
            strategy_id: The rule's identity, stamped onto every trade the
                portfolio records. A :class:`~aqrp.engine.orders.Fill` does not
                carry one, and
                :attr:`~aqrp.domain.positions.Trade.trade_id` is content-addressed
                over it - so a portfolio told nothing produces trades whose
                economics match the engine's exactly and whose identifiers do
                not. Supplying it here makes the identifiers match too.

        Raises:
            RiskConfigurationError: If a stop-based limit is configured. Module
                013's risk context carries no stop loss, so the limit could
                neither be measured nor honestly reported as satisfied; refusing
                to build is the only outcome that does not quietly disable a
                limit somebody asked for.
        """
        configured = [
            name for name in _STOP_BASED_LIMITS if getattr(config.limits, name) is not None
        ]
        if configured:
            message = (
                "stop-based limits cannot be enforced inside a Module 013 run: "
                "the engine's risk context carries no stop loss"
            )
            raise RiskConfigurationError(
                message,
                context={
                    "limits": configured,
                    "alternative": "evaluate ProposedOrder values against PortfolioEngine directly",
                },
            )
        self._portfolio = PortfolioEngine(config, started_at=started_at, audit_retain=audit_retain)
        self._sequence = 0
        self._strategy_id = strategy_id
        # What this control has approved since the last mark. Reset on every
        # mark rather than decremented on every fill: an order that was
        # approved and never filled would otherwise be counted forever, and the
        # control cannot see a cancellation. Reset is exact within a bar and
        # cannot drift across a run.
        self._pending: dict[str, float] = {}
        self._pending_gross = 0.0
        self._pending_net = 0.0

    @property
    def name(self) -> str:
        """Return the control's short identifier."""
        return "portfolio_risk"

    @property
    def portfolio(self) -> PortfolioEngine:
        """Return the portfolio this control gates and observes."""
        return self._portfolio

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Decide whether an order may proceed, and record the reasoning.

        Args:
            context: Module 013's view of the order and the account.

        Returns:
            ``None`` to allow it, or the reason to refuse it -
            :attr:`~aqrp.engine.enums.RejectionReason.INSUFFICIENT_MARGIN` when
            the account cannot fund it and
            :attr:`~aqrp.engine.enums.RejectionReason.RISK_LIMIT` otherwise. The
            full reasoning, which the enumeration cannot carry, is on the
            portfolio's audit trail under the order's identifier.

        The instant the order is evaluated at is the portfolio's own clock - the
        timestamp of the last mark, which the engine takes at the bar the order
        was submitted on. Nothing later is reachable, which is what keeps a
        daily-loss limit honest.

        **Orders already accepted on this bar are counted.** Only a fill moves
        the portfolio, so without this a strategy submitting five orders on one
        bar would have each of them pass a limit alone and breach it together
        once they all filled. Two sources are combined and neither
        double-counts the other: the margin, the position count and the size
        already held come from Module 013, which reserves against every working
        order; the exposure figures come from this control's own tally of what
        it has approved since the last mark, because the engine computes no
        pending exposure at all.
        """
        snapshot = self._portfolio.snapshot()
        self._sequence += 1
        order = ProposedOrder(
            order_id=f"intent-{self._sequence:06d}",
            symbol=context.symbol,
            side=context.side,
            quantity=context.quantity,
            price=context.price,
            spec=context.spec,
            timestamp=snapshot.timestamp,
        )
        decision = self._portfolio.evaluate(order, commitments=self._commitments(context, snapshot))
        if decision.approved:
            self._accept(order)
            return None
        return (
            RejectionReason.INSUFFICIENT_MARGIN
            if decision.breached_rule == "margin"
            else RejectionReason.RISK_LIMIT
        )

    def _commitments(self, context: RiskContext, snapshot: PortfolioSnapshot) -> Commitments:
        """Return what is committed beyond the book, from both sources.

        Args:
            context: Module 013's view, whose margin, position count and held
                size already reserve against every working order.
            snapshot: The portfolio as it is.

        Returns:
            The commitments. The exposure figures add this control's own
            bar-scoped tally to the book's, which is exact within a bar and
            silently omits an order still resting from an earlier one - the same
            gap Module 013 has, named in ``docs/PORTFOLIO_RISK.md``.
        """
        pending = self._pending.get(context.symbol, 0.0)
        exposure = snapshot.exposure
        return Commitments(
            instrument_quantity=context.current_quantity,
            used_margin=context.used_margin,
            free_margin=context.free_margin,
            open_positions=context.open_positions,
            gross=exposure.gross + self._pending_gross,
            net=exposure.net + self._pending_net,
            instrument_gross=exposure.gross_by_instrument.get(context.symbol, 0.0) + abs(pending),
        )

    def _accept(self, order: ProposedOrder) -> None:
        """Record an approved order against this bar's tally.

        Args:
            order: The order that was allowed through.
        """
        signed = order.notional * order.side.sign
        self._pending[order.symbol] = self._pending.get(order.symbol, 0.0) + signed
        self._pending_gross += order.notional
        self._pending_net += signed

    def on_fill(self, fill: Fill, spec: TradingSpec) -> None:
        """Apply one executed leg to the portfolio.

        Args:
            fill: The leg, as the engine settled it.
            spec: The instrument's trading terms. Unused - the portfolio uses
                the terms it was configured with, so a run whose specification
                differs from the portfolio's is caught by the reconciliation
                rather than papered over by adopting the engine's.
        """
        del spec
        self._sequence += 1
        self._portfolio.apply_fill(
            FillEvent.from_fill(fill, sequence=self._sequence, strategy_id=self._strategy_id)
        )

    def on_mark(self, state: AccountState, prices: Mapping[str, float]) -> None:
        """Re-value the portfolio at the bar's marking prices.

        Args:
            state: The engine's account snapshot, for the instant and the index.
            prices: The marking price per instrument.
        """
        self._portfolio.mark(
            MarkEvent(timestamp=state.timestamp, index=state.index, prices=dict(prices))
        )
        self._pending.clear()
        self._pending_gross = 0.0
        self._pending_net = 0.0

    def decisions(self) -> tuple[RiskDecision, ...]:
        """Return every risk decision the run produced, in order."""
        return self._portfolio.audit.decisions()

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and the portfolio's whole configuration."""
        return {"control": self.name, **self._portfolio.fingerprint()}

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"PortfolioRiskControl({self._portfolio!r})"


def registry_from_result(
    result: BacktestResult,
    specs: Mapping[str, TradingSpec],
    *,
    groups: Mapping[str, str] | None = None,
) -> InstrumentRegistry:
    """Build a registry covering every instrument a result traded.

    Args:
        result: The finished run.
        specs: Trading terms per symbol, as the run was given them.
        groups: Group label per symbol; a symbol absent from it reports
            ``unknown`` rather than being assigned one.

    Returns:
        The registry.

    Raises:
        RiskConfigurationError: If the result traded an instrument the supplied
            terms do not cover. Defaulting it would give the position a contract
            size of one, which is wrong by five orders of magnitude for spot FX
            and looks entirely plausible in the output.
    """
    traded = {fill.symbol for fill in result.fills}
    missing = sorted(traded - set(specs))
    if missing:
        message = "the result traded instruments the supplied trading terms do not cover"
        raise RiskConfigurationError(
            message, context={"missing": missing, "supplied": sorted(specs)}
        )
    return InstrumentRegistry.from_specs(dict(specs), groups=groups)


def portfolio_from_result(
    result: BacktestResult,
    *,
    config: PortfolioConfig | None = None,
    specs: Mapping[str, TradingSpec] | None = None,
    groups: Mapping[str, str] | None = None,
) -> PortfolioEngine:
    """Rebuild a portfolio by replaying a finished run's fills.

    Args:
        result: The finished run.
        config: The portfolio configuration to replay under. Built from the
            result's own initial equity and the supplied terms when omitted.
        specs: Trading terms per symbol, required when ``config`` is omitted.
        groups: Group label per symbol, used only when ``config`` is omitted.

    Returns:
        The portfolio, having applied every fill in execution order and marked
        once at the final equity curve instant. Nothing is enforced: the run is
        over, and a limit applied retrospectively would refuse an order that
        already filled.

    Raises:
        RiskConfigurationError: If neither a configuration nor a set of trading
            terms was supplied, or if the terms do not cover what was traded.

    Example:
        The audit path in three lines - the run happened, the portfolio explains
        it::

            portfolio = portfolio_from_result(result, specs=specs, groups=sectors)
            snapshot = portfolio.snapshot()
            snapshot.exposure.by_group
    """
    if config is None:
        if specs is None:
            message = "rebuilding a portfolio needs either a configuration or trading terms"
            raise RiskConfigurationError(message, context={"result": result.name})
        config = PortfolioConfig(
            initial_capital=result.initial_equity,
            instruments=registry_from_result(result, specs, groups=groups),
        )
    started = (
        result.equity.timestamps[0].astype("datetime64[us]").astype(object)
        if len(result.equity)
        else result.final_state.timestamp
    )
    started = _as_utc(started)
    # Read off the manifest rather than asked for: the run recorded which rule
    # produced it, and a trade identifier is content-addressed over that, so a
    # replay that omitted it would produce economically identical trades with
    # different identifiers - which is the one difference an audit cannot
    # tolerate, because it is the difference that makes them look like different
    # trades.
    strategy_id = str(result.manifest.strategy.get("strategy_id", ""))
    portfolio = PortfolioEngine(config, started_at=started)
    for sequence, fill in enumerate(result.fills, start=1):
        portfolio.apply_fill(FillEvent.from_fill(fill, sequence=sequence, strategy_id=strategy_id))
    portfolio.mark(
        MarkEvent(
            timestamp=result.final_state.timestamp,
            index=result.final_state.index,
            prices=_final_prices(result),
        )
    )
    return portfolio


def _final_prices(result: BacktestResult) -> dict[str, float]:
    """Return the last price each instrument was seen at.

    Args:
        result: The finished run.

    Returns:
        The last executed price per symbol. The fills' prices rather than the
        bars' closes, because a result carries the former and not the latter -
        stated as the limitation it is: a position left open at the end is
        marked at its last trade, so a rebuilt portfolio's final unrealised
        profit is zero for any instrument whose last fill opened it. Every
        realised figure is exact.
    """
    prices: dict[str, float] = {}
    for fill in result.fills:
        prices[fill.symbol] = fill.price
    return prices


def _as_utc(moment: Any) -> datetime:
    """Return a datetime in UTC, whatever tzinfo it arrived with.

    Args:
        moment: The instant, aware or naive. NumPy's ``datetime64`` converts to
            a naive datetime, which the portfolio's day boundary would otherwise
            have to guess about - and guessing it wrong shifts every daily loss
            figure by the offset.

    Returns:
        The instant, UTC.
    """
    instant: datetime = moment
    if instant.tzinfo is None:
        return instant.replace(tzinfo=UTC)
    return instant.astimezone(UTC)
