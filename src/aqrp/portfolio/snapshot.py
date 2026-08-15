"""What the portfolio was, at one instant, frozen.

A snapshot is the unit of record. Everything a study, a report or an audit reads
about the portfolio's state comes from one of these, and every one of them is
immutable: a mutable snapshot makes a run's recorded history depend on when its
consumers happened to look at it, which is the one property a record must not
have.

**The accounting vocabulary is stated once, here, and matches Module 013's.**

* **balance** is settled cash. It moves when profit is realised and when a cost
  is paid; an open position does not touch it.
* **equity** is ``balance + unrealised``. It is what the account is worth now,
  and it is the series every drawdown and every daily figure is computed from.
* **used capital** is the margin committed to open positions.
* **available capital** is ``equity - used capital`` - Module 013's free margin,
  under a name a portfolio report uses.
* **portfolio value** is equity. Named separately because the phrase is
  ambiguous elsewhere and unambiguous here.

Nothing above is a redefinition. :meth:`PortfolioSnapshot.check` asserts the
same three identities Module 013 asserts on every bar, so a snapshot that
disagreed with the engine that produced it fails at the snapshot rather than at
the end of the run.

**Reproducibility is a property of the contents, not of the timing.** Two
portfolios fed the same events under the same configuration produce equal
snapshots, field for field, including the ordering of every collection - which
is why positions are sorted and every mapping is built in sorted key order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import RiskState
from aqrp.portfolio.errors import PortfolioIntegrityError
from aqrp.portfolio.exposure import ExposureReport, safe_ratio

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.domain.portfolio import Portfolio
    from aqrp.portfolio.correlation import PortfolioRiskReport
    from aqrp.portfolio.daily import DailyRiskReport
    from aqrp.portfolio.drawdown import DrawdownReport
    from aqrp.portfolio.margin import MarginReport
    from aqrp.portfolio.positions import PositionView

__all__ = ["PortfolioSnapshot"]

#: Tolerance for the accounting identities, matching
#: :mod:`aqrp.engine.accounting` and :mod:`aqrp.domain.portfolio`. Large enough
#: to absorb the rounding of a long sequence of sums, small enough that a real
#: error cannot hide inside it.
IDENTITY_TOLERANCE = 1e-6


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioSnapshot:
    """The portfolio's whole state at one instant.

    Attributes:
        timestamp: The instant, UTC.
        index: The replay index, or the ordinal of the mark that produced it.
        currency: The currency every monetary figure is expressed in.
        position_model: ``netting`` or ``hedging``.
        initial_capital: What the portfolio started with.
        balance: Settled cash.
        equity: ``balance + unrealised_pnl``.
        realised_pnl: Profit crystallised since inception, gross of commission.
        unrealised_pnl: Open profit at the marking prices.
        external_cash: Money that entered or left the account other than by
            trading, signed. Always ``0.0`` for a backtest, which has no
            deposits, and kept out of ``realised_pnl`` so a deposit never looks
            like a winning trade to a statistic downstream.
        commission_paid: Commission since inception.
        spread_paid: Spread cost since inception, already inside fill prices.
        slippage_paid: Slippage cost since inception, already inside fill prices.
        positions: Every open position, in book order.
        exposure: Exposure at every level of aggregation.
        margin: What the book requires and what remains.
        drawdown: How far below the peak the portfolio sits.
        daily: What it has done inside the current trading day.
        portfolio_risk: The joint-distribution view, when one is available.
        risk_state: What the portfolio currently permits.
        breached: The rules currently breached, sorted.
        warnings: The rules currently within the warning band, sorted.
        prices: The marking prices the snapshot was taken at, in symbol order.

    Example:
        >>> from datetime import UTC, datetime
        >>> snapshot = PortfolioSnapshot(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     initial_capital=100_000.0,
        ...     balance=100_000.0,
        ...     equity=100_000.0,
        ... )
        >>> snapshot.portfolio_value
        100000.0
        >>> snapshot.open_positions
        0
        >>> snapshot.check()
    """

    timestamp: datetime
    index: int
    currency: str = "USD"
    position_model: str = "netting"
    initial_capital: float = 0.0
    balance: float = 0.0
    equity: float = 0.0
    realised_pnl: float = 0.0
    unrealised_pnl: float = 0.0
    external_cash: float = 0.0
    commission_paid: float = 0.0
    spread_paid: float = 0.0
    slippage_paid: float = 0.0
    positions: tuple[PositionView, ...] = ()
    exposure: ExposureReport = field(default_factory=lambda: ExposureReport(equity=0.0))
    margin: MarginReport | None = None
    drawdown: DrawdownReport | None = None
    daily: DailyRiskReport | None = None
    portfolio_risk: PortfolioRiskReport | None = None
    risk_state: RiskState = RiskState.NORMAL
    breached: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    prices: tuple[tuple[str, float], ...] = ()

    @property
    def portfolio_value(self) -> float:
        """Return what the portfolio is worth - equity, under its report name."""
        return self.equity

    @property
    def used_capital(self) -> float:
        """Return the margin committed to open positions."""
        return 0.0 if self.margin is None else self.margin.used

    @property
    def available_capital(self) -> float:
        """Return what is available to open more - Module 013's free margin."""
        return self.equity if self.margin is None else self.margin.free

    @property
    def open_positions(self) -> int:
        """Return how many positions or legs are open."""
        return len(self.positions)

    @property
    def open_instruments(self) -> int:
        """Return how many distinct instruments are held.

        Differs from :attr:`open_positions` in a hedged book, where one
        instrument can hold several legs - and the count a "maximum open
        positions" limit means is the one the caller configured, so both are
        reported rather than one being chosen for them.
        """
        return len({position.symbol for position in self.positions})

    @property
    def total_costs(self) -> float:
        """Return every cost paid since inception."""
        return self.commission_paid + self.spread_paid + self.slippage_paid

    @property
    def net_pnl(self) -> float:
        """Return profit since inception, net of commission.

        Returns:
            ``equity - initial_capital - external_cash``. The deposit is
            subtracted because money that was paid in is not profit, and a
            return computed without that subtraction reads a funding event as
            performance.
        """
        return self.equity - self.initial_capital - self.external_cash

    @property
    def total_return(self) -> float:
        """Return profit as a fraction of the capital the portfolio started with.

        Returns:
            The fraction, or ``0.0`` when no initial capital was recorded - in
            which case a return is undefined rather than zero.
        """
        return safe_ratio(self.net_pnl, self.initial_capital)

    @property
    def is_solvent(self) -> bool:
        """Return whether equity is above zero."""
        return self.equity > 0

    @property
    def is_complete(self) -> bool:
        """Return whether every held position could be valued."""
        return self.exposure.is_complete

    def position_for(self, symbol: str) -> PositionView | None:
        """Return the first position in one instrument, if any.

        Args:
            symbol: The instrument.

        Returns:
            The position, or ``None`` when flat in it. In a hedged book this is
            the oldest leg; :meth:`positions_for` returns them all.
        """
        for position in self.positions:
            if position.symbol == symbol:
                return position
        return None

    def positions_for(self, symbol: str) -> tuple[PositionView, ...]:
        """Return every position in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The positions, in book order.
        """
        return tuple(position for position in self.positions if position.symbol == symbol)

    def signed_quantity(self, symbol: str) -> float:
        """Return the net signed size held in one instrument.

        Args:
            symbol: The instrument.

        Returns:
            The sum of the legs' signed sizes, ``0.0`` when flat.
        """
        return sum(
            position.quantity * position.side.sign
            for position in self.positions
            if position.symbol == symbol
        )

    def open_risk(self) -> tuple[float, tuple[str, ...]]:
        """Return the loss the open book would take if every stop were reached.

        Returns:
            ``(measurable_risk, unprotected_symbols)``. The second element is
            the point: a total that silently omitted positions with no stop
            would understate the book's risk by exactly the amount that is
            unbounded, so the caller is handed both numbers and a limit that
            reads only the first is refusing to see the second.
        """
        total = 0.0
        unprotected: list[str] = []
        for position in self.positions:
            risk = position.risk_to_stop()
            if risk is None:
                unprotected.append(position.symbol)
            else:
                total += risk
        return total, tuple(sorted(set(unprotected)))

    def check(self) -> None:
        """Verify the accounting identities on this snapshot.

        Raises:
            PortfolioIntegrityError: If equity is not balance plus unrealised
                profit, if balance does not reconcile with the initial capital
                plus realised profit less commission, or if a figure has become
                non-finite. The same three identities Module 013 asserts, in the
                same direction, so a portfolio that disagreed with the engine
                that fed it fails here rather than in a report a week later.
        """
        _assert_close(
            self,
            "equity != balance + unrealised",
            self.equity,
            self.balance + self.unrealised_pnl,
        )
        _assert_close(
            self,
            "balance != initial + realised - commission + external",
            self.balance,
            self.initial_capital + self.realised_pnl - self.commission_paid + self.external_cash,
        )
        if self.margin is not None:
            _assert_close(
                self,
                "available capital != equity - used capital",
                self.available_capital,
                self.equity - self.used_capital,
            )
        for name, value in (
            ("balance", self.balance),
            ("equity", self.equity),
            ("unrealised_pnl", self.unrealised_pnl),
            ("realised_pnl", self.realised_pnl),
        ):
            if not math.isfinite(value):
                message = "a portfolio figure is not a finite number"
                raise PortfolioIntegrityError(
                    message,
                    context={
                        "field": name,
                        "value": repr(value),
                        "index": self.index,
                        "timestamp": self.timestamp.isoformat(),
                    },
                )

    def to_domain(self) -> Portfolio:
        """Return the domain layer's portable record of this state.

        Returns:
            A :class:`~aqrp.domain.portfolio.Portfolio` whose equity equals this
            snapshot's. ``cash`` is **not** the balance: the domain model's
            identity is ``equity = cash + sum(position_values)``, so cash is the
            balance less what the open positions cost, and the position values
            are their marks. The two models then agree exactly, which
            :meth:`~aqrp.domain.portfolio.Portfolio.check_identity` verifies.

        Raises:
            PortfolioIntegrityError: For a hedged book holding more than one leg
                in an instrument. The domain model refuses two records for one
                symbol - a netted portfolio that held them would double-count
                the instrument in every risk calculation - and aggregating two
                opposing legs into one would discard the fact that both exist,
                which is the whole content of the hedging model.
        """
        from aqrp.domain.portfolio import Portfolio  # noqa: PLC0415 - domain import at the boundary

        symbols = [position.symbol for position in self.positions]
        duplicates = sorted({symbol for symbol in symbols if symbols.count(symbol) > 1})
        if duplicates:
            message = "a hedged book cannot be expressed as a netted portfolio snapshot"
            raise PortfolioIntegrityError(
                message,
                context={
                    "duplicates": duplicates,
                    "position_model": self.position_model,
                    "timestamp": self.timestamp.isoformat(),
                },
            )
        values = tuple(position.exposure for position in self.positions)
        invested = sum(position.cost_basis * position.side.sign for position in self.positions)
        return Portfolio(
            timestamp=self.timestamp,
            cash=self.balance - invested,
            positions=tuple(position.domain for position in self.positions),
            position_values=values,
            realised_pnl=self.realised_pnl,
            commission_paid=self.commission_paid,
            initial_capital=self.initial_capital,
            base_currency=self.currency,
        )

    def to_dict(self) -> dict[str, object]:
        """Return the snapshot as a JSON-serialisable mapping.

        Returns:
            Every figure, with nested reports expanded. Deterministic: two equal
            snapshots produce equal mappings, key for key and in the same order.
        """
        return {
            "timestamp": self.timestamp.isoformat(),
            "index": self.index,
            "currency": self.currency,
            "position_model": self.position_model,
            "initial_capital": self.initial_capital,
            "balance": self.balance,
            "equity": self.equity,
            "portfolio_value": self.portfolio_value,
            "used_capital": self.used_capital,
            "available_capital": self.available_capital,
            "realised_pnl": self.realised_pnl,
            "unrealised_pnl": self.unrealised_pnl,
            "external_cash": self.external_cash,
            "net_pnl": self.net_pnl,
            "total_return": self.total_return,
            "commission_paid": self.commission_paid,
            "spread_paid": self.spread_paid,
            "slippage_paid": self.slippage_paid,
            "total_costs": self.total_costs,
            "open_positions": self.open_positions,
            "open_instruments": self.open_instruments,
            "risk_state": str(self.risk_state),
            "breached": list(self.breached),
            "warnings": list(self.warnings),
            "exposure": self.exposure.to_dict(),
            "margin": None if self.margin is None else self.margin.to_dict(),
            "drawdown": None if self.drawdown is None else self.drawdown.to_dict(),
            "daily": None if self.daily is None else self.daily.to_dict(),
            "portfolio_risk": (
                None if self.portfolio_risk is None else self.portfolio_risk.to_dict()
            ),
            "prices": dict(self.prices),
            "positions": [
                {
                    "position_id": position.position_id,
                    "symbol": position.symbol,
                    "side": str(position.side),
                    "quantity": position.quantity,
                    "average_entry_price": position.average_entry_price,
                    "cost_basis": position.cost_basis,
                    "market_value": position.market_value,
                    "exposure": position.exposure,
                    "unrealised_pnl": position.unrealised_pnl,
                    "realised_pnl": position.realised_pnl,
                    "opened_at": position.opened_at.isoformat(),
                    "updated_at": position.updated_at.isoformat(),
                    "holding_seconds": position.holding_duration.total_seconds(),
                    "currency": position.currency,
                    "group": position.group,
                    "asset_class": position.asset_class,
                    "stop_loss": position.stop_loss,
                    "take_profit": position.take_profit,
                }
                for position in self.positions
            ],
        }


def _assert_close(snapshot: PortfolioSnapshot, what: str, recorded: float, computed: float) -> None:
    """Raise when two figures that must be equal are not.

    Args:
        snapshot: The snapshot, for the error context.
        what: Description of the identity, for the message.
        recorded: The figure the snapshot carries.
        computed: The figure derived independently.

    Raises:
        PortfolioIntegrityError: If the two differ beyond the tolerance, scaled
            by the magnitude involved so a hundred-million-unit book is not
            failed by a rounding error in its fifteenth significant figure.
    """
    difference = abs(recorded - computed)
    scale = max(1.0, abs(recorded), abs(computed))
    if difference > IDENTITY_TOLERANCE * scale:
        message = f"portfolio accounting identity violated: {what}"
        raise PortfolioIntegrityError(
            message,
            context={
                "index": snapshot.index,
                "timestamp": snapshot.timestamp.isoformat(),
                "recorded": recorded,
                "computed": computed,
                "difference": difference,
                "tolerance": IDENTITY_TOLERANCE * scale,
            },
        )
