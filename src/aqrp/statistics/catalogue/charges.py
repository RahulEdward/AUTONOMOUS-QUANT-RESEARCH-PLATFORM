"""Cost metrics over recorded economics, with unrecorded lines reported absent.

Ten measurements, and the family's defining property is what it refuses to do:
nothing here runs a cost model. Every figure is a sum of lines the source already
recorded, and a component the source did not record is ``NOT_APPLICABLE`` rather
than ``0.00``.

That distinction is worth money. A backtest result carries commission, spread and
slippage on every fill and nets market impact and venue fees away. A report showing
``impact 0.00`` beside those three is indistinguishable from a report over a
strategy too small to move the market - and the difference between the two is
whether the strategy survives being scaled. Impact and fees become measurable only
when the caller supplies Module 014's
:class:`~aqrp.execution.costing.CostBreakdown` records, and the metrics say so.

**Each ratio names its denominator.** Cost over gross profit, cost over traded
notional, cost per trade and cost per fill are four different questions. A single
"cost ratio" answers none of them.

Complexity. Every metric here is ``O(1)`` over the cost summary the context built
once from an already-summed ledger.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import CostComponent, MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_COSTS = (MetricInput.COSTS,)
_COSTS_AND_TRADES = (MetricInput.COSTS, MetricInput.TRADES)

_UNRECORDED = "the source did not record this cost component"


def _component(context: MetricContext, component: CostComponent) -> float | None:
    """Return one recorded cost component, or ``None`` when it was not recorded.

    Args:
        context: The derived cost summary.
        component: The component.

    Returns:
        The amount, or ``None``.
    """
    summary = context.costs()
    return {
        CostComponent.COMMISSION: summary.commission,
        CostComponent.SPREAD: summary.spread,
        CostComponent.SLIPPAGE: summary.slippage,
        CostComponent.IMPACT: summary.impact,
        CostComponent.FEES: summary.fees,
        CostComponent.NOTIONAL: summary.traded_notional,
    }[component]


def metrics() -> tuple[Metric, ...]:
    """Return every cost metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "cost.commission",
            "commission",
            "the broker's charge summed across every executed leg, as the source recorded it",
            lambda context: _component(context, CostComponent.COMMISSION),
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason=_UNRECORDED,
        ),
        define(
            "cost.spread",
            "spread cost",
            "the cost of crossing the bid-ask spread, summed across every executed leg",
            lambda context: _component(context, CostComponent.SPREAD),
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason=_UNRECORDED,
        ),
        define(
            "cost.slippage",
            "slippage",
            "modelled execution drift away from the tradeable price, summed across legs",
            lambda context: _component(context, CostComponent.SLIPPAGE),
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason=_UNRECORDED,
        ),
        define(
            "cost.impact",
            "market impact",
            (
                "the size-driven price component, summed across legs; recorded only when "
                "Module 014 cost breakdowns were supplied, because a backtest result nets "
                "impact into its fill prices"
            ),
            lambda context: _component(context, CostComponent.IMPACT),
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason="market impact was not recorded; supply Module 014 cost breakdowns",
        ),
        define(
            "cost.fees",
            "fees",
            (
                "every charge that is not the broker's - exchange, clearing, regulatory - "
                "summed across legs; recorded only when Module 014 cost breakdowns were "
                "supplied"
            ),
            lambda context: _component(context, CostComponent.FEES),
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason="venue fees were not recorded; supply Module 014 cost breakdowns",
        ),
        define(
            "cost.total",
            "total transaction cost",
            (
                "every recorded cost component summed; the total covers the recorded "
                "components only, and the result names which those were"
            ),
            lambda context: context.costs().total,
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason="the source recorded no execution costs",
        ),
        define(
            "cost.fills",
            "executed legs",
            "how many executed legs the cost totals cover",
            lambda context: float(context.costs().fills),
            category=MetricCategory.COST,
            unit=MetricUnit.COUNT,
            requires=_COSTS,
            reason="the source recorded no execution costs",
        ),
        define(
            "cost.share_of_gross_profit",
            "cost over gross profit",
            "total recorded cost divided by the winning trades' summed net P&L",
            lambda context: context.costs().share_of_gross_profit,
            category=MetricCategory.COST,
            unit=MetricUnit.RATIO,
            requires=_COSTS_AND_TRADES,
            direction=Direction.LOWER,
            reason="no trade was profitable, so the denominator is zero",
        ),
        define(
            "cost.share_of_notional",
            "cost over notional",
            (
                "total recorded cost divided by the traded notional; the notional is the "
                "sum of both legs' value per trade, or the breakdowns' own when supplied"
            ),
            lambda context: context.costs().share_of_notional,
            category=MetricCategory.COST,
            unit=MetricUnit.RATIO,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason="the source recorded no traded notional",
        ),
        define(
            "cost.per_trade",
            "cost per trade",
            "total recorded cost divided by the number of completed round trips",
            lambda context: context.costs().per_trade,
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS_AND_TRADES,
            direction=Direction.LOWER,
            reason="the source holds no trade records",
        ),
        define(
            "cost.per_fill",
            "cost per executed leg",
            "total recorded cost divided by the number of executed legs",
            lambda context: context.costs().per_fill,
            category=MetricCategory.COST,
            unit=MetricUnit.CURRENCY,
            requires=_COSTS,
            direction=Direction.LOWER,
            reason="the source recorded no executed legs",
        ),
    )
