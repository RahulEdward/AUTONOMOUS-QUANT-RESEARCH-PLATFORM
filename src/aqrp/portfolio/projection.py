"""What the portfolio would look like if the order filled.

Risk is evaluated on the **projected** portfolio, never on the current one. The
distinction is the whole point of the exercise: a book at eighty per cent of its
exposure limit passes every check that reads the current state, and the order
that takes it to a hundred and ten per cent passes with it. Every rule in this
package therefore reads a :class:`Projection`, and a rule that read the snapshot
alone would be a rule that permits its own limit to be exceeded exactly once.

**The projection assumes the fill and nothing else.** It moves the position, the
exposure, the margin and the position count. It does not assume a price move, a
cost that was not declared, a stop being reached, or anything the order does not
already say. A projection that guessed at slippage would be a cost model, and
there is one of those already.

**A reversal is projected as what it ends up being.** An order larger than an
opposing position leaves the portfolio holding exposure the other way, and the
projection carries that - not the intermediate flat state that exists for no
instants at all.

**Hedging and netting project differently, and the model says which.** Under
netting an opposing order shrinks the instrument's one position, so its gross
exposure is ``|held + order|``. Under hedging it opens a second leg unless it is
declared an exit, so the instrument's gross exposure is ``held + |order|``. Using
the netting arithmetic on a hedged book would understate the gross exposure of
every hedge by exactly twice the smaller leg.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import OrderDirection, PositionModel
from aqrp.portfolio.exposure import safe_ratio
from aqrp.portfolio.metadata import UNKNOWN

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.portfolio.config import PortfolioConfig
    from aqrp.portfolio.orders import ProposedOrder
    from aqrp.portfolio.snapshot import PortfolioSnapshot

__all__ = ["Commitments", "Projection", "project"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Commitments:
    """What is already committed beyond what the book holds.

    An order that has been approved and has not yet filled has moved nothing:
    only a fill moves the portfolio. But it *will* move it, and a risk check
    that ignored it would let a strategy submit five orders on one bar, each of
    which passes a limit on its own and which together breach it once they all
    fill. A venue reserves against a working order; so does this.

    The portfolio cannot discover working orders for itself - it is told about
    fills and marks, and about nothing else - so the caller supplies what it
    knows. Every field is optional and ``None`` means *use the book's own
    figure*, which is the right answer for the standalone path where the caller
    holds no orders at all.

    Attributes:
        instrument_quantity: Signed size in the order's instrument, including
            working orders. Module 013 computes exactly this and puts it on
            :attr:`~aqrp.engine.specs.RiskContext.current_quantity`.
        used_margin: Margin committed, including what working orders reserve.
        free_margin: Margin available after that reservation.
        open_positions: How many positions would be open if every working order
            filled.
        gross: Total absolute exposure including working orders.
        net: Total signed exposure including working orders.
        instrument_gross: Absolute exposure to the order's instrument, including
            working orders.

    Example:
        >>> Commitments(free_margin=1_000.0).free_margin
        1000.0
        >>> Commitments().gross is None
        True
    """

    instrument_quantity: float | None = None
    used_margin: float | None = None
    free_margin: float | None = None
    open_positions: int | None = None
    gross: float | None = None
    net: float | None = None
    instrument_gross: float | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the commitments as a JSON-serialisable mapping, for the record."""
        return {
            "instrument_quantity": self.instrument_quantity,
            "used_margin": self.used_margin,
            "free_margin": self.free_margin,
            "open_positions": self.open_positions,
            "gross": self.gross,
            "net": self.net,
            "instrument_gross": self.instrument_gross,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Projection:
    """The portfolio before and after one hypothetical fill.

    Every field is a pair in spirit: the plain name is the state now, the
    ``projected_`` name is the state the order would produce. Rules read both,
    so a decision can say *how far* a limit was exceeded rather than only that
    it was.

    Attributes:
        direction: What the order does to risk.
        equity: Account worth now.
        projected_equity: Account worth after the order's declared costs.
        instrument_quantity: Signed size held in the order's instrument.
        projected_instrument_quantity: The same after the fill.
        instrument_gross: Absolute exposure to that instrument, in the account
            currency.
        projected_instrument_gross: The same after the fill.
        group: The instrument's declared group, or ``unknown``.
        group_gross: Absolute exposure to that group.
        projected_group_gross: The same after the fill.
        gross: Total absolute exposure.
        projected_gross: The same after the fill.
        net: Total signed exposure.
        projected_net: The same after the fill.
        used_margin: Margin committed now.
        projected_used_margin: The same after the fill.
        free_margin: Margin available now.
        order_margin: What the order itself would require.
        open_positions: How many positions are open now.
        projected_open_positions: The same after the fill.
        gross_by_instrument: Absolute exposure per instrument now, for the
            concentration measure.
        projected_gross_by_instrument: The same after the fill.
        open_risk: What the open book would lose if every stop it has were
            reached.
        unprotected: The held instruments with no stop, whose loss is unbounded
            and therefore absent from ``open_risk``.
        order_risk: What this order would lose if its stop were reached, or
            ``None`` when it declared none.
        order_notional: The order's notional, in the account currency.
        daily_loss_fraction: The current day's loss, as a fraction of the day's
            starting equity.
        drawdown_fraction: The current fall from peak equity, as a fraction.
        valuation_complete: Whether every held position could be valued.
        order_valuable: Whether the order itself could be converted into the
            account currency.

    Example:
        >>> projection = Projection(
        ...     direction=OrderDirection.INCREASING,
        ...     equity=100_000.0,
        ...     projected_equity=100_000.0,
        ...     gross=80_000.0,
        ...     projected_gross=110_000.0,
        ... )
        >>> projection.gross_fraction
        0.8
        >>> projection.projected_gross_fraction
        1.1
    """

    direction: OrderDirection = OrderDirection.NEUTRAL
    equity: float = 0.0
    projected_equity: float = 0.0
    instrument_quantity: float = 0.0
    projected_instrument_quantity: float = 0.0
    instrument_gross: float = 0.0
    projected_instrument_gross: float = 0.0
    group: str = UNKNOWN
    group_gross: float = 0.0
    projected_group_gross: float = 0.0
    gross: float = 0.0
    projected_gross: float = 0.0
    net: float = 0.0
    projected_net: float = 0.0
    used_margin: float = 0.0
    projected_used_margin: float = 0.0
    free_margin: float = 0.0
    order_margin: float = 0.0
    open_positions: int = 0
    projected_open_positions: int = 0
    gross_by_instrument: Mapping[str, float] = field(default_factory=dict)
    projected_gross_by_instrument: Mapping[str, float] = field(default_factory=dict)
    open_risk: float = 0.0
    unprotected: tuple[str, ...] = ()
    order_risk: float | None = None
    order_notional: float = 0.0
    daily_loss_fraction: float = 0.0
    drawdown_fraction: float = 0.0
    valuation_complete: bool = True
    order_valuable: bool = True

    @property
    def gross_fraction(self) -> float:
        """Return gross exposure as a fraction of equity, now."""
        return safe_ratio(self.gross, self.equity)

    @property
    def projected_gross_fraction(self) -> float:
        """Return gross exposure as a fraction of equity, after the order."""
        return safe_ratio(self.projected_gross, self.projected_equity)

    @property
    def net_fraction(self) -> float:
        """Return absolute net exposure as a fraction of equity, now."""
        return safe_ratio(abs(self.net), self.equity)

    @property
    def projected_net_fraction(self) -> float:
        """Return absolute net exposure as a fraction of equity, after the order."""
        return safe_ratio(abs(self.projected_net), self.projected_equity)

    @property
    def instrument_fraction(self) -> float:
        """Return the instrument's exposure as a fraction of equity, now."""
        return safe_ratio(self.instrument_gross, self.equity)

    @property
    def projected_instrument_fraction(self) -> float:
        """Return the instrument's exposure as a fraction of equity, after."""
        return safe_ratio(self.projected_instrument_gross, self.projected_equity)

    @property
    def group_fraction(self) -> float:
        """Return the group's exposure as a fraction of equity, now."""
        return safe_ratio(self.group_gross, self.equity)

    @property
    def projected_group_fraction(self) -> float:
        """Return the group's exposure as a fraction of equity, after."""
        return safe_ratio(self.projected_group_gross, self.projected_equity)

    @property
    def allocation(self) -> float:
        """Return committed margin as a fraction of equity, now."""
        return safe_ratio(self.used_margin, self.equity)

    @property
    def projected_allocation(self) -> float:
        """Return committed margin as a fraction of equity, after the order."""
        return safe_ratio(self.projected_used_margin, self.projected_equity)

    @property
    def concentration(self) -> float:
        """Return the largest instrument's share of gross exposure, now."""
        if not self.gross_by_instrument:
            return 0.0
        return safe_ratio(max(self.gross_by_instrument.values()), self.gross)

    @property
    def projected_concentration(self) -> float:
        """Return the largest instrument's share of gross exposure, after.

        Returns:
            The fraction in ``[0, 1]``, or ``0.0`` for a book that would be
            flat. Taken over every instrument rather than only the one being
            traded: an order that *reduces* the largest position raises the
            concentration of whichever position becomes the largest, and a
            measure that only looked at the traded instrument would miss it.
        """
        if not self.projected_gross_by_instrument or self.projected_gross <= 0:
            return 0.0
        return safe_ratio(max(self.projected_gross_by_instrument.values()), self.projected_gross)

    @property
    def projected_open_risk(self) -> float:
        """Return the stop-based risk of the book plus this order.

        Returns:
            The open book's measurable risk plus the order's, when the order
            declared a stop. An order with no stop adds nothing here and is
            reported through :attr:`order_risk` being ``None`` instead - adding
            a zero would say the order is riskless.
        """
        return self.open_risk + (self.order_risk or 0.0)

    @property
    def order_risk_fraction(self) -> float | None:
        """Return the order's stop-based risk as a fraction of equity.

        Returns:
            The fraction, or ``None`` when the order declared no usable stop.
        """
        if self.order_risk is None:
            return None
        return safe_ratio(self.order_risk, self.projected_equity)

    @property
    def portfolio_risk_fraction(self) -> float:
        """Return the projected stop-based risk as a fraction of equity."""
        return safe_ratio(self.projected_open_risk, self.projected_equity)

    def to_dict(self) -> dict[str, object]:
        """Return the projection as a JSON-serialisable mapping, for the record."""
        return {
            "direction": str(self.direction),
            "equity": self.equity,
            "projected_equity": self.projected_equity,
            "instrument_quantity": self.instrument_quantity,
            "projected_instrument_quantity": self.projected_instrument_quantity,
            "instrument_gross": self.instrument_gross,
            "projected_instrument_gross": self.projected_instrument_gross,
            "group": self.group,
            "group_gross": self.group_gross,
            "projected_group_gross": self.projected_group_gross,
            "gross": self.gross,
            "projected_gross": self.projected_gross,
            "net": self.net,
            "projected_net": self.projected_net,
            "used_margin": self.used_margin,
            "projected_used_margin": self.projected_used_margin,
            "free_margin": self.free_margin,
            "order_margin": self.order_margin,
            "order_notional": self.order_notional,
            "open_positions": self.open_positions,
            "projected_open_positions": self.projected_open_positions,
            "open_risk": self.open_risk,
            "order_risk": self.order_risk,
            "unprotected": list(self.unprotected),
            "daily_loss_fraction": self.daily_loss_fraction,
            "drawdown_fraction": self.drawdown_fraction,
            "valuation_complete": self.valuation_complete,
            "order_valuable": self.order_valuable,
        }


def project(
    order: ProposedOrder,
    *,
    snapshot: PortfolioSnapshot,
    config: PortfolioConfig,
    commitments: Commitments | None = None,
) -> Projection:
    """Compute what one order would do to the portfolio.

    Args:
        order: The proposal.
        snapshot: The portfolio as it is, frozen.
        config: The policies in force - which decides the position model, the
            margin model and the currency the figures are expressed in.
        commitments: What working orders have already committed, when the caller
            knows. ``None`` uses the book's own figures, which is correct for a
            caller holding no orders.

    Returns:
        The projection. Deterministic in its inputs and reading nothing else,
        which is what makes a decision reproducible from its own record.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.portfolio.config import PortfolioConfig
        >>> from aqrp.portfolio.metadata import InstrumentRegistry
        >>> from aqrp.portfolio.orders import ProposedOrder
        >>> from aqrp.portfolio.snapshot import PortfolioSnapshot
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> config = PortfolioConfig(
        ...     initial_capital=100_000.0,
        ...     instruments=InstrumentRegistry.from_specs({"ES": spec}),
        ... )
        >>> snapshot = PortfolioSnapshot(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     initial_capital=100_000.0,
        ...     balance=100_000.0,
        ...     equity=100_000.0,
        ... )
        >>> order = ProposedOrder(
        ...     order_id="o1",
        ...     symbol="ES",
        ...     side=Side.BUY,
        ...     quantity=1.0,
        ...     price=5000.0,
        ...     spec=spec,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ... )
        >>> projection = project(order, snapshot=snapshot, config=config)
        >>> projection.projected_gross
        250000.0
        >>> projection.projected_open_positions
        1
    """
    metadata = config.instruments.require(order.symbol)
    exposure = snapshot.exposure
    committed = commitments or Commitments()

    # Every starting figure is the book's unless the caller knows about working
    # orders the book has not seen. Resolved once, here, so no rule below has to
    # remember which of the two it should be reading.
    held = _or_book(committed.instrument_quantity, snapshot.signed_quantity(order.symbol))
    used_margin = _or_book(committed.used_margin, snapshot.used_capital)
    free_margin = _or_book(committed.free_margin, snapshot.available_capital)
    open_positions = int(_or_book(committed.open_positions, snapshot.open_positions))
    gross = _or_book(committed.gross, exposure.gross)
    net = _or_book(committed.net, exposure.net)
    direction = order.direction(held)

    conversion = config.valuation.convert(
        order.notional, currency=metadata.currency, at=order.timestamp
    )
    order_notional = conversion.amount if conversion.available else 0.0
    signed_delta = order_notional * order.side.sign

    instrument_net = exposure.by_instrument.get(order.symbol, 0.0)
    instrument_gross = _or_book(
        committed.instrument_gross, exposure.gross_by_instrument.get(order.symbol, 0.0)
    )
    projected_instrument_net = instrument_net + signed_delta
    if config.position_model is PositionModel.NETTING and committed.instrument_gross is None:
        projected_instrument_gross = abs(projected_instrument_net)
    elif direction is OrderDirection.REDUCING:
        projected_instrument_gross = max(0.0, instrument_gross - order_notional)
    else:
        projected_instrument_gross = instrument_gross + order_notional

    projected_gross = gross - instrument_gross + projected_instrument_gross
    projected_net = net + signed_delta
    projected_group_gross = _projected_group(
        exposure.by_group.get(metadata.group, 0.0), instrument_net, projected_instrument_net
    )

    margin_model = config.margin
    order_margin = margin_model.initial(quantity=order.quantity, price=order.price, spec=order.spec)
    if direction is OrderDirection.REDUCING:
        projected_used = max(0.0, used_margin - order_margin)
    elif direction is OrderDirection.NEUTRAL:
        projected_used = used_margin
    else:
        projected_used = used_margin + order_margin

    projected_positions = _projected_position_count(
        snapshot=snapshot,
        symbol=order.symbol,
        direction=direction,
        model=config.position_model,
        projected_instrument_quantity=held + order.signed_quantity,
        open_positions=open_positions,
    )

    projected_by_instrument = dict(exposure.gross_by_instrument)
    if projected_instrument_gross > 0:
        projected_by_instrument[order.symbol] = projected_instrument_gross
    else:
        projected_by_instrument.pop(order.symbol, None)

    open_risk, unprotected = snapshot.open_risk()
    projected_equity = snapshot.equity - order.estimated_cost

    return Projection(
        direction=direction,
        equity=snapshot.equity,
        projected_equity=projected_equity,
        instrument_quantity=held,
        projected_instrument_quantity=held + order.signed_quantity,
        instrument_gross=instrument_gross,
        projected_instrument_gross=projected_instrument_gross,
        group=metadata.group,
        group_gross=abs(exposure.by_group.get(metadata.group, 0.0)),
        projected_group_gross=projected_group_gross,
        gross=gross,
        projected_gross=projected_gross,
        net=net,
        projected_net=projected_net,
        used_margin=used_margin,
        projected_used_margin=projected_used,
        free_margin=free_margin,
        order_margin=order_margin,
        open_positions=open_positions,
        projected_open_positions=projected_positions,
        gross_by_instrument=dict(sorted(exposure.gross_by_instrument.items())),
        projected_gross_by_instrument=dict(sorted(projected_by_instrument.items())),
        open_risk=open_risk,
        unprotected=unprotected,
        order_risk=order.stop_risk(),
        order_notional=order_notional,
        daily_loss_fraction=0.0 if snapshot.daily is None else snapshot.daily.loss_fraction,
        drawdown_fraction=0.0 if snapshot.drawdown is None else snapshot.drawdown.fraction,
        valuation_complete=exposure.is_complete,
        order_valuable=conversion.available,
    )


def _projected_group(
    group_net: float, instrument_net: float, projected_instrument_net: float
) -> float:
    """Return a group's absolute exposure after one instrument inside it moves.

    Args:
        group_net: The group's signed exposure now.
        instrument_net: The instrument's signed exposure now.
        projected_instrument_net: The instrument's signed exposure after.

    Returns:
        The group's absolute exposure after the change. The group's *net* is
        adjusted and then made absolute, rather than summing absolutes: a group
        holding a long and an offsetting short is not concentrated in that
        group, and summing magnitudes would say it was.
    """
    return abs(group_net - instrument_net + projected_instrument_net)


def _projected_position_count(
    *,
    snapshot: PortfolioSnapshot,
    symbol: str,
    direction: OrderDirection,
    model: PositionModel,
    projected_instrument_quantity: float,
    open_positions: int,
) -> int:
    """Return how many positions would be open after the order.

    Args:
        snapshot: The portfolio as it is.
        symbol: The order's instrument.
        direction: What the order does to risk.
        model: Netting or hedging.
        projected_instrument_quantity: The instrument's signed size afterwards.
        open_positions: How many are open now, including any the caller knows
            working orders would add.

    Returns:
        The count. Under netting a position appears when a flat instrument is
        traded and disappears when one is fully closed; under hedging an
        opening order always adds a leg, which is the model's defining
        behaviour and the reason the two counts differ.
    """
    held = len(snapshot.positions_for(symbol))
    if direction is OrderDirection.NEUTRAL:
        return open_positions
    if model is PositionModel.HEDGING:
        if direction is OrderDirection.INCREASING:
            return open_positions + 1
        return open_positions  # a partial close may leave the leg open
    if abs(projected_instrument_quantity) <= _FLAT:
        return open_positions - held
    return open_positions + (1 if held == 0 else 0)


def _or_book(committed: float | int | None, book: float) -> float:
    """Return the caller's committed figure, or the book's when it has none.

    Args:
        committed: What the caller knows, including working orders.
        book: What the portfolio holds.

    Returns:
        The committed figure when supplied, otherwise the book's. Written once
        so no rule below has to remember which it should be reading.
    """
    return book if committed is None else float(committed)


#: Matches Module 013's flat epsilon, so a close that lands a few ulps short of
#: the position does not leave a phantom position in the projected count.
_FLAT = 1e-9
