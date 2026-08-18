"""Cost statistics over recorded economics, never over a second cost model.

Module 014 owns what trading costs. This module owns what the costs a run
*already paid* look like when they are added up, and it runs no model of its own.
That separation is not tidiness: a statistics layer that re-derived a spread would
eventually derive a different one from the execution layer, and a report whose cost
line disagrees with the equity curve it sits beside is worse than one with no cost
line at all.

**Every figure is a sum of recorded lines.** Commission, spread, slippage, impact
and fees come from the source's own records - the fill ledger's three columns, or
the five in Module 014's :class:`~aqrp.execution.costing.CostBreakdown` when the
caller supplies the re-costed stream. Nothing is inferred from a price, a volume
or a participation rate.

**An unrecorded component is absent, not zero.** A backtest result nets impact and
fees away; reporting them as ``0.00`` would be indistinguishable from a strategy
too small to move the market and too cheap to be charged. Both are reported
``NOT_APPLICABLE`` unless the breakdowns were supplied.

**Ratios name their denominator.** Cost over gross profit, cost over traded
notional and cost per trade are three different questions with three different
answers, and a "cost ratio" that does not say which is being answered has answered
none of them.

Complexity. Every figure here is read from an already-summed
:class:`~aqrp.statistics.observations.CostLedger`: ``O(1)`` beyond the ``O(f)``
summation the adapter did once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.statistics.enums import CostComponent
from aqrp.statistics.numerics import safe_ratio

if TYPE_CHECKING:
    from aqrp.statistics.observations import CostLedger
    from aqrp.statistics.trades import TradeSummary

__all__ = ["CostSummary", "analyse"]


@dataclass(frozen=True, slots=True, kw_only=True)
class CostSummary:
    """What trading cost, and what it cost relative to.

    Attributes:
        recorded: Which components the source measured.
        commission: The broker's charge, or ``None`` when unrecorded.
        spread: The cost of crossing the spread.
        slippage: Execution drift.
        impact: The size-driven price component.
        fees: Every non-broker charge.
        total: Every recorded component, summed.
        fills: How many executed legs the totals cover.
        traded_notional: What the notional ratios are expressed against.
        share_of_gross_profit: Total cost over the winners' gross profit.
        share_of_notional: Total cost over traded notional.
        per_trade: Total cost over the number of completed trades.
        per_fill: Total cost over the number of executed legs.

    Example:
        >>> summary = CostSummary(recorded=frozenset(), total=0.0)
        >>> summary.per_trade is None
        True
    """

    recorded: frozenset[CostComponent]
    commission: float | None = None
    spread: float | None = None
    slippage: float | None = None
    impact: float | None = None
    fees: float | None = None
    total: float = 0.0
    fills: int = 0
    traded_notional: float | None = None
    share_of_gross_profit: float | None = None
    share_of_notional: float | None = None
    per_trade: float | None = None
    per_fill: float | None = None

    @property
    def is_empty(self) -> bool:
        """Return whether the source recorded no cost component at all."""
        return not (self.recorded - {CostComponent.NOTIONAL})

    def has(self, component: CostComponent) -> bool:
        """Return whether the source recorded one component.

        Args:
            component: The component.

        Returns:
            ``True`` when it was measured.
        """
        return component in self.recorded

    def describe(self) -> dict[str, Any]:
        """Return the summary as a JSON-ready mapping.

        Returns:
            Every line and every ratio, with an unrecorded component rendered as
            ``None`` beside the ``recorded`` list that explains why.
        """
        return {
            "recorded": sorted(component.value for component in self.recorded),
            "commission": self.commission,
            "spread": self.spread,
            "slippage": self.slippage,
            "impact": self.impact,
            "fees": self.fees,
            "total": self.total,
            "fills": self.fills,
            "traded_notional": self.traded_notional,
            "share_of_gross_profit": self.share_of_gross_profit,
            "share_of_notional": self.share_of_notional,
            "per_trade": self.per_trade,
            "per_fill": self.per_fill,
        }


def analyse(ledger: CostLedger, trades: TradeSummary) -> CostSummary:
    """Return the cost statistics a recorded ledger supports.

    Args:
        ledger: What the source recorded, already summed.
        trades: The trade summary, for the two denominators that come from it -
            the gross profit and the trade count. Passed in rather than recomputed,
            so that the cost report and the trade report cannot disagree about how
            many trades there were.

    Returns:
        The summary. A ratio whose denominator is zero is ``None`` rather than an
        infinity, under the same policy every other ratio in this package obeys.

    Example:
        >>> from aqrp.statistics.observations import CostLedger
        >>> from aqrp.statistics.trades import TradeSummary
        >>> analyse(CostLedger(), TradeSummary()).is_empty
        True
    """
    total = ledger.total
    notional = ledger.amount(CostComponent.NOTIONAL)
    return CostSummary(
        recorded=ledger.recorded,
        commission=ledger.amount(CostComponent.COMMISSION),
        spread=ledger.amount(CostComponent.SPREAD),
        slippage=ledger.amount(CostComponent.SLIPPAGE),
        impact=ledger.amount(CostComponent.IMPACT),
        fees=ledger.amount(CostComponent.FEES),
        total=total,
        fills=ledger.fills,
        traded_notional=notional,
        share_of_gross_profit=safe_ratio(total, trades.gross_profit),
        share_of_notional=safe_ratio(total, notional) if notional is not None else None,
        per_trade=safe_ratio(total, trades.count),
        per_fill=safe_ratio(total, ledger.fills),
    )
