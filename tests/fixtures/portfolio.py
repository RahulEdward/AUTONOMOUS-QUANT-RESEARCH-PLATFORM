"""Shared building blocks for the portfolio and risk suite.

Every fixture here is small enough that its expected outcome can be worked out
on paper, for the reason the engine and execution fixtures give: a reference
test whose expected value came out of the code under test is a test that the
code agrees with itself.

The instruments are chosen so the arithmetic is checkable. ``UNIT`` has a
contract size of one and a leverage of one, so notional, margin and cost basis
are all the same number and none of them can hide a missing multiplier. ``ES``
has a contract size of fifty and a leverage of twenty, which is exactly where a
missing multiplier or a missing divisor does hide.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from aqrp.domain.enums import AssetClass, Side
from aqrp.domain.instrument import Instrument
from aqrp.engine.specs import TradingSpec
from aqrp.portfolio.config import PortfolioConfig, RiskLimits
from aqrp.portfolio.engine import PortfolioEngine
from aqrp.portfolio.events import FillEvent, MarkEvent
from aqrp.portfolio.metadata import InstrumentRegistry
from aqrp.portfolio.orders import ProposedOrder

__all__ = [
    "ES",
    "EURO",
    "GEARED",
    "START",
    "UNIT",
    "UNIT_B",
    "at",
    "config",
    "fill",
    "mark",
    "portfolio",
    "proposal",
    "registry",
]

#: One point of price is one currency unit and margin is full notional, so every
#: figure in a test is the same number read three ways.
UNIT = TradingSpec(
    instrument=TradingSpec.equity("UNIT", tick_size=0.01).instrument,
    minimum_size=0.0,
    size_step=0.0,
    leverage=1.0,
)

#: A second instrument on identical terms, for the multi-instrument fixtures.
UNIT_B = TradingSpec(
    instrument=TradingSpec.equity("UNITB", tick_size=0.01).instrument,
    minimum_size=0.0,
    size_step=0.0,
    leverage=1.0,
)

#: A contract size of one and a leverage of ten. The instrument for testing a
#: *policy* limit: on :data:`UNIT` margin equals full notional, so the margin
#: check - which is arithmetic and is evaluated first - refuses an over-exposed
#: order before any exposure limit is reached, and a test written against
#: :data:`UNIT` would be asserting the wrong rule.
GEARED = TradingSpec(
    instrument=Instrument(
        symbol="GEAR", asset_class=AssetClass.EQUITY, tick_size=0.01, contract_size=1.0
    ),
    minimum_size=0.0,
    size_step=0.0,
    leverage=10.0,
)

#: A contract size of fifty and a leverage of twenty, so a test that forgot
#: either fails.
ES = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)

#: Settles in EUR, so a portfolio holding it needs a rate or must say it cannot.
EURO = TradingSpec(
    instrument=Instrument(
        symbol="EUROX",
        asset_class=AssetClass.EQUITY,
        tick_size=0.01,
        contract_size=1.0,
        quote_currency="EUR",
    ),
    minimum_size=0.0,
    size_step=0.0,
    leverage=1.0,
)

#: The instant every fixture run starts at.
START = datetime(2026, 1, 1, tzinfo=UTC)


def at(days: float = 0.0) -> datetime:
    """Return an instant a number of days after the fixture start.

    Args:
        days: How far after :data:`START`, fractional days allowed.

    Returns:
        The instant, UTC.
    """
    return START + timedelta(days=days)


def registry(*specs: TradingSpec, groups: dict[str, str] | None = None) -> InstrumentRegistry:
    """Return a registry over the given instruments.

    Args:
        *specs: The instruments; :data:`UNIT` alone when none are given.
        groups: Group label per symbol.

    Returns:
        The registry.
    """
    chosen = specs or (UNIT,)
    return InstrumentRegistry.from_specs({spec.symbol: spec for spec in chosen}, groups=groups)


def config(
    *specs: TradingSpec,
    capital: float = 100_000.0,
    limits: RiskLimits | None = None,
    groups: dict[str, str] | None = None,
    **changes: Any,
) -> PortfolioConfig:
    """Return a portfolio configuration over the given instruments.

    Args:
        *specs: The instruments; :data:`UNIT` alone when none are given.
        capital: Starting capital.
        limits: The limits in force; none by default.
        groups: Group label per symbol.
        **changes: Any other field of the configuration.

    Returns:
        The configuration.
    """
    return PortfolioConfig(
        initial_capital=capital,
        instruments=registry(*specs, groups=groups),
        limits=limits or RiskLimits(),
        **changes,
    )


def portfolio(
    *specs: TradingSpec,
    capital: float = 100_000.0,
    limits: RiskLimits | None = None,
    groups: dict[str, str] | None = None,
    history: int | None = None,
    audit_retain: int | None = None,
    **changes: Any,
) -> PortfolioEngine:
    """Return an open portfolio over the given instruments.

    Args:
        *specs: The instruments; :data:`UNIT` alone when none are given.
        capital: Starting capital.
        limits: The limits in force.
        groups: Group label per symbol.
        history: How many snapshots to retain.
        audit_retain: How many risk decisions to retain.
        **changes: Any other field of the configuration.

    Returns:
        The portfolio, started at :data:`START`.
    """
    return PortfolioEngine(
        config(*specs, capital=capital, limits=limits, groups=groups, **changes),
        started_at=START,
        history=history,
        audit_retain=audit_retain,
    )


def fill(  # noqa: PLR0913 - one keyword per field of a fill; grouping them into
    # a settings object would hide them from the tests that read best when the
    # whole leg is visible at the call site.
    *,
    fill_id: str = "f1",
    order_id: str | None = None,
    symbol: str = "UNIT",
    side: Side = Side.BUY,
    quantity: float = 10.0,
    price: float = 100.0,
    reference_price: float | None = None,
    index: int = 0,
    days: float = 0.0,
    commission: float = 0.0,
    spread_cost: float = 0.0,
    slippage_cost: float = 0.0,
    is_exit: bool = False,
    stop_loss: float | None = None,
    take_profit: float | None = None,
) -> FillEvent:
    """Build one executed leg.

    Args:
        fill_id: Unique identifier, the de-duplication key.
        order_id: The order it belongs to; ``fill_id`` when omitted.
        symbol: The instrument.
        side: The direction.
        quantity: Size traded.
        price: The price paid, after costs.
        reference_price: The price the terms implied; ``price`` when omitted.
        index: The replay index.
        days: How far after :data:`START` it executed.
        commission: Commission on this leg.
        spread_cost: Spread cost, already inside ``price``.
        slippage_cost: Slippage cost, already inside ``price``.
        is_exit: Whether it reduced exposure - load-bearing under hedging.
        stop_loss: Protective level to attach.
        take_profit: Target to attach.

    Returns:
        The event.
    """
    return FillEvent(
        fill_id=fill_id,
        order_id=order_id or fill_id,
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        reference_price=price if reference_price is None else reference_price,
        timestamp=at(days),
        index=index,
        commission=commission,
        spread_cost=spread_cost,
        slippage_cost=slippage_cost,
        is_exit=is_exit,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )


def mark(prices: dict[str, float] | None = None, *, index: int = 0, days: float = 0.0) -> MarkEvent:
    """Build one marking event.

    Args:
        prices: Price per symbol; ``UNIT`` at 100 when omitted.
        index: The replay index.
        days: How far after :data:`START` the mark is taken.

    Returns:
        The event.
    """
    return MarkEvent(
        timestamp=at(days), index=index, prices=prices if prices is not None else {"UNIT": 100.0}
    )


def proposal(  # noqa: PLR0913 - same reason as `fill`
    *,
    order_id: str = "o1",
    symbol: str = "UNIT",
    side: Side = Side.BUY,
    quantity: float = 10.0,
    price: float = 100.0,
    spec: TradingSpec | None = None,
    days: float = 0.0,
    stop_loss: float | None = None,
    estimated_cost: float = 0.0,
    reduce_only: bool = False,
) -> ProposedOrder:
    """Build one order for the risk engine to rule on.

    Args:
        order_id: The order's identifier.
        symbol: The instrument.
        side: The direction.
        quantity: The size.
        price: The price it would trade at.
        spec: The instrument's terms; :data:`UNIT` when omitted.
        days: How far after :data:`START` it was proposed.
        stop_loss: The protective level, when the caller declares one.
        estimated_cost: What the order is expected to cost.
        reduce_only: Whether it may only reduce.

    Returns:
        The proposal.
    """
    return ProposedOrder(
        order_id=order_id,
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        spec=spec or UNIT,
        timestamp=at(days),
        stop_loss=stop_loss,
        estimated_cost=estimated_cost,
        reduce_only=reduce_only,
    )
