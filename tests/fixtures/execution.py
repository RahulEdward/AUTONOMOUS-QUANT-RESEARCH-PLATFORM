"""Shared building blocks for the execution and transaction-cost suite.

Every fixture here is small enough that its expected outcome can be worked out
on paper, for the reason the engine fixtures give: a reference test whose
expected value came out of the code under test is a test that the code agrees
with itself.

The instruments are chosen so the arithmetic is checkable. ``unit_instrument``
has a contract size of one, so a one-point move is one currency unit and no
multiplication is needed to verify a cost. ``ES`` has a contract size of fifty,
which is where a missing multiplier would otherwise hide.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from aqrp.domain.enums import OrderType, Side, TimeInForce
from aqrp.domain.orders import OrderRequest
from aqrp.engine.orders import WorkingOrder
from aqrp.engine.specs import BarSnapshot, ExecutionContext, TradingSpec
from aqrp.execution.recosting import RecordedFill

__all__ = [
    "COUNTING_SPEC",
    "ES_SPEC",
    "bar",
    "context",
    "order",
    "recorded",
]

#: One point of price is one currency unit, so a cost in the tests is the same
#: number whether it is read as a price move or as money.
COUNTING_SPEC = TradingSpec(
    instrument=TradingSpec.equity("X", tick_size=0.01).instrument,
    minimum_size=0.0,
    size_step=0.0,
    leverage=1.0,
)

#: A contract size of fifty, so a test that forgot the multiplier fails.
ES_SPEC = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)


def bar(
    *,
    symbol: str = "X",
    index: int = 1,
    open: float = 100.0,  # noqa: A002 - the OHLC field is named `open`
    high: float | None = None,
    low: float | None = None,
    close: float | None = None,
    volume: float = 1_000.0,
    timestamp: datetime | None = None,
) -> BarSnapshot:
    """Build one bar, defaulting the columns to a flat print.

    Args:
        symbol: The instrument.
        index: Position in the replay.
        open: Opening price.
        high: High price; the open when omitted.
        low: Low price; the open when omitted.
        close: Closing price; the open when omitted.
        volume: Traded volume.
        timestamp: The instant; a fixed UTC date when omitted.

    Returns:
        The snapshot. A flat bar by default, so any price difference in a test
        comes from the model rather than from the bar's shape.
    """
    return BarSnapshot(
        symbol=symbol,
        index=index,
        timestamp=timestamp or datetime(2026, 1, 2, tzinfo=UTC),
        open=open,
        high=open if high is None else high,
        low=open if low is None else low,
        close=open if close is None else close,
        volume=volume,
    )


def order(  # noqa: PLR0913 - one keyword per order field; grouping them
    # into a settings object would hide them from the tests that read best
    # when the whole order is visible at the call site.
    *,
    side: Side = Side.BUY,
    quantity: float = 10.0,
    order_type: OrderType = OrderType.MARKET,
    limit_price: float | None = None,
    stop_price: float | None = None,
    time_in_force: TimeInForce = TimeInForce.GTC,
    symbol: str = "X",
    submitted_index: int = 0,
    activation_index: int = 1,
    filled_quantity: float = 0.0,
    reduce_only: bool = False,
    sequence: int = 1,
) -> WorkingOrder:
    """Build one working order.

    Args:
        side: The direction.
        quantity: The size asked for.
        order_type: How it executes.
        limit_price: The limit, for a limit or stop-limit order.
        stop_price: The stop, for a stop or stop-limit order.
        time_in_force: How long it stays live.
        symbol: The instrument.
        submitted_index: The bar it was submitted on.
        activation_index: The first bar it may execute on.
        filled_quantity: How much has already traded, for a partial-fill test.
        reduce_only: Whether it may only reduce exposure.
        sequence: Its submission sequence.

    Returns:
        The working order.
    """
    return WorkingOrder(
        order_id=f"sim-{sequence:06d}",
        sequence=sequence,
        request=OrderRequest(
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            time_in_force=time_in_force,
            reduce_only=reduce_only,
        ),
        submitted_index=submitted_index,
        activation_index=activation_index,
        filled_quantity=filled_quantity,
        reduce_only=reduce_only,
    )


def context(
    snapshot: BarSnapshot | None = None,
    *,
    spec: TradingSpec | None = None,
    is_first_bar: bool = True,
    permits_same_bar: bool = False,
    previous_close: float | None = None,
) -> ExecutionContext:
    """Build the closed context an execution model is handed.

    Args:
        snapshot: The bar; a default flat bar when omitted.
        spec: The instrument's terms; :data:`COUNTING_SPEC` when omitted.
        is_first_bar: Whether the order became live on this bar.
        permits_same_bar: Whether same-bar execution is allowed.
        previous_close: The prior bar's close, for gap detection.

    Returns:
        The context.
    """
    return ExecutionContext(
        bar=snapshot or bar(),
        spec=spec or COUNTING_SPEC,
        is_first_bar=is_first_bar,
        permits_same_bar=permits_same_bar,
        previous_close=previous_close,
    )


def recorded(
    *,
    sequence: int = 1,
    side: Side = Side.BUY,
    quantity: float = 10.0,
    reference_price: float = 100.0,
    symbol: str = "X",
    index: int = 1,
    requested_quantity: float | None = None,
    remaining_quantity: float = 0.0,
    **extra: Any,
) -> RecordedFill:
    """Build one recorded fill, for a re-costing test.

    Args:
        sequence: The leg's ordinal in the run.
        side: The direction.
        quantity: Size traded.
        reference_price: What the order's terms implied.
        symbol: The instrument.
        index: The replay index.
        requested_quantity: What the order asked for; ``quantity`` when omitted.
        remaining_quantity: What was still working after this leg.
        **extra: Any other field of the record.

    Returns:
        The recorded fill.
    """
    return RecordedFill(
        order_id=f"sim-{sequence:06d}",
        fill_id=f"sim-{sequence:06d}-{sequence}",
        sequence=sequence,
        symbol=symbol,
        side=side,
        quantity=quantity,
        requested_quantity=quantity if requested_quantity is None else requested_quantity,
        remaining_quantity=remaining_quantity,
        reference_price=reference_price,
        timestamp=datetime(2026, 1, 2, tzinfo=UTC),
        index=index,
        **extra,
    )
