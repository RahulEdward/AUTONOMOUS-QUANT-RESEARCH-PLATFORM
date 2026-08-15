"""Re-pricing a recorded order stream without re-running the strategy.

Module 014's headline capability, and the reason Module 013 records a *reference
price* beside every executed price. A backtest answers two questions at once -
"what would this rule have decided?" and "what would those decisions have
cost?" - and they have different lifetimes. The decisions are a property of the
rule and the data. The costs are a property of a broker, a venue and a year, and
they change without the rule changing at all.

So they are separable, and here they are separated:

.. code-block:: text

    run once   →  order stream  →  cost model A  →  economics A
                       │
                       └────────  →  cost model B  →  economics B

The order stream is identical in both branches - same orders, same quantities,
same reference prices, same bars - and only the economics move. That is asserted
by test in both directions: the stream's digest is unchanged, and the totals are
not.

**What this is for.** Asking whether a rule survives a doubled spread costs one
replay rather than two, which matters when the replay is ten million bars. More
importantly it makes the question *honest*: re-running the strategy under
different costs lets the rule react to them, so the second run is a different
experiment. Re-costing holds the decisions fixed, which is the comparison
somebody actually meant.

**What it is not for.** It cannot tell you what a rule would have done under
different costs - only what its recorded decisions would have cost. A strategy
whose stop distances depend on the spread is a strategy whose orders change when
the spread does, and for that one re-runs the engine. The distinction is
recorded here because a report that confused the two would be making a stronger
claim than the method supports.

**One caveat, stated rather than buried.** A seeded slippage model draws from
the fill's ordinal in the run. :func:`order_stream_from_result` numbers fills by
their position in the ledger, which matches the engine's draw index in every
ordinary run; they diverge only if a fill was refused *after* its number was
drawn, which happens when costs drive a price to zero or below. Where that
occurred the run has a cancelled order in its ledger saying so, and a stochastic
re-costing of that stream reproduces the original draws from the first such
order onward only if the caller renumbers. Deterministic cost models are
unaffected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.engine.specs import BarSnapshot
from aqrp.execution.enums import ExecutionReason
from aqrp.execution.errors import RecostingError
from aqrp.execution.identity import digest_of

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.domain.chunks import BarChunk
    from aqrp.domain.enums import Side
    from aqrp.engine.result import BacktestResult
    from aqrp.engine.specs import TradingSpec
    from aqrp.execution.costing import CostBreakdown, TransactionCostModel

__all__ = [
    "CostedFill",
    "OrderStream",
    "RecordedFill",
    "RecostReport",
    "order_stream_from_result",
    "recost",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedFill:
    """One executed leg, recorded with everything a re-costing needs.

    Every field is a *decision* or an *observation* - what was traded, when, at
    what the market implied. Nothing here is a cost, which is the point: a
    stream carrying its own costs could not be re-costed without a reader
    wondering which set was in force.

    Attributes:
        order_id: The order this leg belongs to.
        fill_id: This leg's own identifier, unique within the stream.
        sequence: The leg's ordinal in the run, from one. What a seeded cost
            model draws against.
        symbol: Instrument traded.
        side: Direction of the leg.
        quantity: Size traded, unsigned.
        requested_quantity: What the whole order asked for.
        remaining_quantity: What was still working after this leg.
        reference_price: The price the order's terms implied, before costs.
        timestamp: When it executed, UTC.
        index: The replay index it executed at.
        is_exit: Whether the leg reduced an existing position.
        execution_reason: Why it traded at that price.
        note: The execution model's own note.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> fill = RecordedFill(
        ...     order_id="sim-000001",
        ...     fill_id="sim-000001-1",
        ...     sequence=1,
        ...     symbol="X",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     requested_quantity=5.0,
        ...     remaining_quantity=3.0,
        ...     reference_price=100.0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=1,
        ... )
        >>> fill.is_partial
        True
    """

    order_id: str
    fill_id: str
    sequence: int
    symbol: str
    side: Side
    quantity: float
    requested_quantity: float
    remaining_quantity: float
    reference_price: float
    timestamp: datetime
    index: int
    is_exit: bool = False
    execution_reason: ExecutionReason = ExecutionReason.UNKNOWN
    note: str = ""

    @property
    def is_partial(self) -> bool:
        """Return whether this leg left part of its order still working."""
        return self.remaining_quantity > _QUANTITY_EPSILON

    def identity(self) -> dict[str, Any]:
        """Return the decision this leg records, without any cost.

        Returns:
            A JSON-serialisable mapping. What :meth:`OrderStream.digest` hashes,
            and therefore the precise definition of "the same order stream":
            the same orders, sizes, instants and reference prices. Change a cost
            model and this is unchanged; change the strategy and it is not.
        """
        return {
            "order_id": self.order_id,
            "fill_id": self.fill_id,
            "sequence": self.sequence,
            "symbol": self.symbol,
            "side": str(self.side),
            "quantity": self.quantity,
            "requested_quantity": self.requested_quantity,
            "remaining_quantity": self.remaining_quantity,
            "reference_price": self.reference_price,
            "timestamp": self.timestamp.isoformat(),
            "index": self.index,
            "is_exit": self.is_exit,
            "execution_reason": str(self.execution_reason),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderStream:
    """Every recorded leg of a run, with what a cost model needs to price it.

    Attributes:
        fills: The legs, in execution order.
        specs: Trading terms per symbol. Required: a contract size is what turns
            a price move into money, and a stream that defaulted it would price
            a spot-FX fill five orders of magnitude wrong.
        bars: The bars each instrument printed, keyed by symbol. Optional, and
            required in practice by any model that reads volume or range - which
            is why :meth:`bar_for` raises rather than returning ``None`` when a
            model asks for one that is not there.

    Example:
        >>> OrderStream(fills=(), specs={}).digest().startswith("stream-")
        True
    """

    fills: tuple[RecordedFill, ...] = ()
    specs: Mapping[str, TradingSpec] = field(default_factory=dict)
    bars: Mapping[str, BarChunk] | None = None

    def __len__(self) -> int:
        """Return how many legs the stream holds."""
        return len(self.fills)

    def __bool__(self) -> bool:
        """Return whether the stream holds any legs."""
        return bool(self.fills)

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the instruments traded, sorted."""
        return tuple(sorted({fill.symbol for fill in self.fills}))

    def spec_for(self, symbol: str) -> TradingSpec:
        """Return an instrument's trading terms.

        Args:
            symbol: The instrument.

        Returns:
            The declared terms.

        Raises:
            RecostingError: If none were declared. Refused rather than
                defaulted: a generic specification would silently value a
                one-point move at one currency unit, which is right for a cash
                equity and wrong by five orders of magnitude for spot FX.
        """
        spec = self.specs.get(symbol)
        if spec is None:
            message = "the order stream has no trading terms for an instrument it traded"
            raise RecostingError(
                message, context={"symbol": symbol, "declared": sorted(self.specs)}
            )
        return spec

    def bar_for(self, fill: RecordedFill) -> BarSnapshot | None:
        """Return the bar a leg executed against, when the stream carries one.

        Args:
            fill: The leg.

        Returns:
            The bar, or ``None`` when the stream carries no bars at all - which
            is a legitimate stream for a cost model that reads none.

        Raises:
            RecostingError: If bars were supplied but do not cover this leg. A
                partial bar set is a mistake rather than a choice, and silently
                pricing half a stream against volume and half without it would
                produce a report whose two halves are not comparable.
        """
        if self.bars is None:
            return None
        chunk = self.bars.get(fill.symbol)
        if chunk is None or not 0 <= fill.index < len(chunk):
            message = "the order stream's bars do not cover a fill it recorded"
            raise RecostingError(
                message,
                context={
                    "symbol": fill.symbol,
                    "index": fill.index,
                    "bars": len(chunk) if chunk is not None else 0,
                },
            )
        return BarSnapshot(
            symbol=fill.symbol,
            index=fill.index,
            timestamp=fill.timestamp,
            open=float(chunk.open[fill.index]),
            high=float(chunk.high[fill.index]),
            low=float(chunk.low[fill.index]),
            close=float(chunk.close[fill.index]),
            volume=float(chunk.volume[fill.index]),
        )

    def digest(self) -> str:
        """Return one identifier for the decisions this stream records.

        Returns:
            A content-addressed identifier prefixed ``stream-``. Two streams
            with the same digest record the same orders at the same reference
            prices, whatever they cost. A re-costing report carries it, so a
            comparison of two reports can prove that only the costs differed -
            which is the claim re-costing exists to support and the one a reader
            would otherwise have to take on trust.
        """
        return digest_of([fill.identity() for fill in self.fills], prefix="stream")


@dataclass(frozen=True, slots=True, kw_only=True)
class CostedFill:
    """One recorded leg, priced under a particular cost model.

    Attributes:
        fill: What was traded - unchanged by the costing.
        breakdown: What it cost, decomposed.
    """

    fill: RecordedFill
    breakdown: CostBreakdown

    def to_dict(self) -> dict[str, Any]:
        """Return the leg and its costs as a JSON-serialisable mapping."""
        return {**self.fill.identity(), "costs": self.breakdown.to_dict()}


@dataclass(frozen=True, slots=True, kw_only=True)
class RecostReport:
    """What a recorded stream costs under one cost model.

    Attributes:
        fills: Every leg with its breakdown, in execution order.
        stream_digest: The identity of the decisions priced. Equal across two
            reports means the same orders were priced.
        cost_digest: The identity of the cost model that priced them.
        cost_fingerprint: That model's components, named.

    Example:
        >>> report = RecostReport(fills=(), stream_digest="stream-x", cost_digest="costs-y")
        >>> report.totals()["total_cost"]
        0.0
    """

    fills: tuple[CostedFill, ...] = ()
    stream_digest: str = ""
    cost_digest: str = ""
    cost_fingerprint: dict[str, Any] = field(default_factory=dict)

    def __len__(self) -> int:
        """Return how many legs were priced."""
        return len(self.fills)

    def totals(self) -> dict[str, float]:
        """Return every cost component, summed across the stream.

        Returns:
            The five components, the two aggregates and the net cash. Broken out
            rather than netted, for the reason the whole module exists: a rule
            killed by the spread and one killed by commission need different
            fixes.
        """
        breakdowns = [costed.breakdown for costed in self.fills]
        return {
            "spread": sum((item.spread_cost for item in breakdowns), 0.0),
            "slippage": sum((item.slippage_cost for item in breakdowns), 0.0),
            "impact": sum((item.impact_cost for item in breakdowns), 0.0),
            "commission": sum((item.commission for item in breakdowns), 0.0),
            "fees": sum((item.fee_total for item in breakdowns), 0.0),
            "price_cost": sum((item.price_cost for item in breakdowns), 0.0),
            "total_cost": sum((item.total_cost for item in breakdowns), 0.0),
            "net_execution_value": sum((item.net_execution_value for item in breakdowns), 0.0),
        }

    def fees_by_kind(self) -> dict[str, float]:
        """Return the fee total per :class:`~aqrp.execution.enums.FeeKind`.

        Returns:
            Kind to total, sorted. What a reconciliation against a venue's
            schedule reads.
        """
        tally: dict[str, float] = {}
        for costed in self.fills:
            for charge in costed.breakdown.fees:
                key = str(charge.kind)
                tally[key] = tally.get(key, 0.0) + charge.amount
        return dict(sorted(tally.items()))

    def prices_the_same_decisions_as(self, other: RecostReport) -> bool:
        """Return whether two reports priced the same recorded decisions.

        Args:
            other: The report to compare against.

        Returns:
            Whether the stream digests match. The precondition for comparing two
            cost models: two reports over different order streams differ for
            reasons that have nothing to do with their costs, and a table
            placing them side by side would be making a claim it cannot support.
        """
        return bool(self.stream_digest) and self.stream_digest == other.stream_digest

    def difference(self, other: RecostReport) -> dict[str, float]:
        """Return this report's totals minus another's, component by component.

        Args:
            other: The report to subtract.

        Returns:
            The per-component deltas.

        Raises:
            RecostingError: If the two priced different order streams. Refused
                rather than computed: the difference between two reports over
                different decisions is not a cost difference, and reporting it
                as one is the specific mistake this method exists to prevent.
        """
        if not self.prices_the_same_decisions_as(other):
            message = "two reports over different order streams cannot be differenced"
            raise RecostingError(
                message,
                context={"stream": self.stream_digest, "other_stream": other.stream_digest},
            )
        mine, theirs = self.totals(), other.totals()
        return {key: mine[key] - theirs[key] for key in sorted(mine)}

    def to_dict(self) -> dict[str, Any]:
        """Return the report's identity and totals as a mapping.

        The per-fill breakdowns are excluded: a run with a million fills has a
        report that does not belong in a JSON document, and :attr:`fills` is
        there for a caller who wants them.
        """
        return {
            "stream_digest": self.stream_digest,
            "cost_digest": self.cost_digest,
            "cost_model": self.cost_fingerprint,
            "fills": len(self.fills),
            "totals": self.totals(),
            "fees_by_kind": self.fees_by_kind(),
        }


def recost(stream: OrderStream, costs: TransactionCostModel) -> RecostReport:
    """Price a recorded order stream under a cost model.

    Args:
        stream: The recorded decisions.
        costs: What to price them with.

    Returns:
        The report, carrying both digests so a reader can verify that a
        comparison against another report holds the decisions fixed.

    Raises:
        RecostingError: If the stream lacks trading terms or bars a model needs.
        ExecutionConfigurationError: If a cost component is unusable, or if the
            costs drive a fill price to zero or below.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.costs import FixedSpread
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.execution.costing import TransactionCostModel
        >>> fill = RecordedFill(
        ...     order_id="sim-000001",
        ...     fill_id="sim-000001-1",
        ...     sequence=1,
        ...     symbol="X",
        ...     side=Side.BUY,
        ...     quantity=10.0,
        ...     requested_quantity=10.0,
        ...     remaining_quantity=0.0,
        ...     reference_price=100.0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=1,
        ... )
        >>> stream = OrderStream(fills=(fill,), specs={"X": TradingSpec.equity("X")})
        >>> cheap = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.02)))
        >>> dear = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.10)))
        >>> cheap.stream_digest == dear.stream_digest
        True
        >>> round(cheap.totals()["spread"], 6), round(dear.totals()["spread"], 6)
        (0.1, 0.5)
    """
    costed = [
        CostedFill(
            fill=fill,
            breakdown=costs.breakdown(
                reference_price=fill.reference_price,
                quantity=fill.quantity,
                side=fill.side,
                spec=stream.spec_for(fill.symbol),
                bar=stream.bar_for(fill),
                sequence=fill.sequence,
            ),
        )
        for fill in stream.fills
    ]
    return RecostReport(
        fills=tuple(costed),
        stream_digest=stream.digest(),
        cost_digest=costs.digest(),
        cost_fingerprint=costs.fingerprint(),
    )


def order_stream_from_result(
    result: BacktestResult,
    *,
    specs: Mapping[str, TradingSpec],
    data: Mapping[str, BarChunk] | None = None,
) -> OrderStream:
    """Extract the recorded order stream from a completed backtest.

    Args:
        result: The run to read.
        specs: Trading terms per symbol - the same ones the run used, which the
            result does not carry in an executable form.
        data: The bars the run replayed, for a cost model that reads volume or
            range. Optional; a model that reads neither does not need them.

    Returns:
        The stream, in execution order, with each leg's remaining quantity
        reconstructed from the order it belongs to.

    The costs the run actually charged are deliberately **not** carried over.
    A stream that remembered them would invite a report that mixed two cost
    models' numbers, and the whole point is that the decisions and the costs are
    separable.
    """
    requested = {
        record.order_id: record.result.requested_quantity for record in result.orders.records()
    }
    filled_so_far: dict[str, float] = {}
    fills: list[RecordedFill] = []

    for position, leg in enumerate(result.fills.fills(), start=1):
        done = filled_so_far.get(leg.order_id, 0.0) + leg.quantity
        filled_so_far[leg.order_id] = done
        asked = requested.get(leg.order_id, done)
        fills.append(
            RecordedFill(
                order_id=leg.order_id,
                fill_id=f"{leg.order_id}-{position}",
                sequence=position,
                symbol=leg.symbol,
                side=leg.side,
                quantity=leg.quantity,
                requested_quantity=asked,
                remaining_quantity=max(0.0, asked - done),
                reference_price=leg.reference_price,
                timestamp=leg.timestamp,
                index=leg.index,
                is_exit=leg.is_exit,
                execution_reason=ExecutionReason.from_note(leg.note),
                note=leg.note,
            )
        )
    return OrderStream(fills=tuple(fills), specs=dict(specs), bars=dict(data) if data else None)


#: Matches Module 013's order-book tolerance: a sequence of partial fills
#: summing to the requested quantity lands a few ulps below it, and an order
#: reported as 1e-16 outstanding would read as partially filled forever.
_QUANTITY_EPSILON = 1e-9
