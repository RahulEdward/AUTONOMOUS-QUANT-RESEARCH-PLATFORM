"""Trade influence, long/short stability, instrument attribution, and reordering.

How much of a result rests on a handful of trades is the question a robustness
analysis most often exists to answer, and it is the question where the temptation
to cheat is strongest in both directions - dropping the losers to make a curve
look better, or dropping the winners to make a critique look sharper. So the
selection rules are a closed vocabulary, every rule needs a number the caller
supplied, and nothing in this module searches for that number.

**Predefined stress test, or data-mined stress test.** "Remove the five largest
winners" is a stress test somebody wrote down. "Remove however many winners it
takes to break this" is a data-mined result dressed as one, and the two produce
identical tables. The only thing that separates them is
:class:`~aqrp.robustness.enums.Provenance` on the specification, which the caller
declares and the report prints. This module cannot tell which it was given, and it
never pretends to: it records what it was told and refuses to imply more.

**Withholding a trade invalidates the recorded equity curve.** The curve is what
happened, and what happened included the trade. So these scenarios run on the
reconstructed path - the cumulative net P&L of the retained trades - and their
degradation is computed against the baseline reconstructed *the same way*. That
second half matters more than it looks: comparing a rebuilt curve against the
source's recorded curve reports the reconstruction as though it were the
perturbation, and on a strategy that holds positions for weeks the reconstruction
is by far the larger of the two.

**Reordering is a control, not a stress test.** Its purpose is narrow and worth
stating plainly: an order-independent statistic - the trade count, the win rate,
the profit factor, the expectancy - must be *unchanged* by re-sequencing, and a
scenario showing one move has found a bug rather than a fragility. Every
order-dependent statistic - every drawdown figure, every streak - changes by
construction, and the view says so in a warning rather than inviting a reader to
treat the change as evidence about the strategy.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from aqrp.domain.enums import Side
from aqrp.robustness.enums import CheckFamily, PerturbationKind, TradeSelection
from aqrp.robustness.perturbations.base import Skip
from aqrp.robustness.spec import RobustnessSpec
from aqrp.robustness.views import trade_view
from aqrp.statistics.enums import TradeSide

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.domain.positions import Trade
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec
    from aqrp.robustness.views import DerivedView

__all__ = ["CHECKS", "apply_trade_reorder", "apply_trade_subset", "baseline_trade_view"]

#: What a reordering scenario says about itself, so that no reader mistakes an
#: order-dependent statistic's movement for a finding about the strategy.
_REORDER_WARNING = (
    "re-sequencing changes every order-dependent statistic by construction: the "
    "drawdown family and the streak counts are not comparable across this scenario, "
    "and an order-independent statistic that moved indicates a defect rather than a "
    "fragility"
)


def baseline_trade_view(context: RobustnessContext) -> DerivedView:
    """Return the baseline reconstructed the way a trade scenario is.

    Args:
        context: The baseline.

    Returns:
        The whole trade ledger on the reconstructed path. Every trade scenario
        compares against this rather than against the source's recorded curve,
        because the reconstruction and the perturbation are two different changes
        and a comparison that folded them together would attribute the larger of
        them to the smaller.
    """
    return trade_view(
        context.observations,
        context.observations.trades,
        reconstruction=context.config.trade_reconstruction,
        suffix="trades:all",
    )


def _selected(spec: PerturbationSpec, trades: Sequence[Trade]) -> tuple[tuple[Trade, ...], int]:
    """Return the trades a selection rule keeps, and how many it withheld.

    Args:
        spec: The perturbation, carrying the rule and its parameter.
        trades: Every completed trade, in closing order.

    Returns:
        The retained trades in closing order, and the withheld count.

    Raises:
        Skip: If the rule needs more trades than the ledger holds, or names an
            identifier the ledger does not carry. Reported rather than clamped:
            "remove the top ten winners" over a result with six trades is a test
            the caller cannot have meant, and quietly removing six instead would
            put a row in a table under a heading that misdescribes it.
    """
    rule = TradeSelection(spec.parameter("selection"))
    total = len(trades)
    match rule:
        case TradeSelection.TOP_WINNERS | TradeSelection.TOP_LOSERS:
            count = int(spec.parameter("count", 0))
            if count >= total:
                message = "the rule withholds at least as many trades as the ledger holds"
                raise Skip(message, count=count, trades=total)
            # Sorted by net P&L, with the trade identifier breaking ties, so two
            # trades earning the same amount are withheld in a stable order rather
            # than in whatever order the sort happened to produce.
            ranked = sorted(trades, key=lambda item: (item.net_pnl, item.trade_id))
            doomed = (
                {item.trade_id for item in ranked[-count:]}
                if rule is TradeSelection.TOP_WINNERS
                else {item.trade_id for item in ranked[:count]}
            )
            kept = tuple(item for item in trades if item.trade_id not in doomed)
        case TradeSelection.NAMED_TRADES | TradeSelection.LEAVE_ONE_OUT:
            named = set(spec.parameter("trade_ids", []))
            present = {item.trade_id for item in trades}
            missing = sorted(named - present)
            if missing:
                message = "the rule names a trade the ledger does not hold"
                raise Skip(message, trade_ids=missing, trades=total)
            kept = tuple(item for item in trades if item.trade_id not in named)
        case TradeSelection.PERIOD:
            start = datetime.fromisoformat(spec.parameter("start"))
            end = datetime.fromisoformat(spec.parameter("end"))
            kept = tuple(item for item in trades if not start <= item.exit_time < end)
        case TradeSelection.SIDE:
            wanted = TradeSide(spec.parameter("side"))
            side = Side.BUY if wanted is TradeSide.LONG else Side.SELL
            kept = tuple(item for item in trades if item.side is side)
        case TradeSelection.SYMBOL:
            symbols = set(spec.parameter("symbols", []))
            kept = tuple(item for item in trades if item.symbol in symbols)
    return kept, total - len(kept)


def apply_trade_subset(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Keep the trades an explicitly configured rule selects.

    Args:
        spec: The perturbation, carrying the rule and its parameter.
        context: The baseline.

    Returns:
        The derived view on the reconstructed path, carrying the baseline's own
        reconstruction as its comparison reference.

    Raises:
        Skip: If the source recorded no trade at all, or the rule cannot be
            applied to the ledger it was given.
    """
    trades = context.observations.trades
    if not trades:
        message = "the source recorded no completed trade, so no trade scenario can apply"
        raise Skip(message, source=context.observations.identity.source_id)
    kept, withheld = _selected(spec, trades)
    view = trade_view(
        context.observations,
        kept,
        reconstruction=context.config.trade_reconstruction,
        suffix=f"trades:{spec.fingerprint()[:12]}",
    )
    return view.against(
        baseline_trade_view(context).observations,
        selection=spec.parameter("selection"),
        trades_withheld=withheld,
    )


def apply_trade_reorder(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Re-sequence the completed trades under an explicitly named ordering.

    Args:
        spec: Carrying ``ordering`` - ``reverse`` or ``by_symbol``.
        context: The baseline.

    Returns:
        The derived view on the reconstructed path, carrying the warning that
        every order-dependent statistic changed by construction. The trades
        themselves are untouched; only the sequence in which the reconstructed
        path accumulates them moves.

    Raises:
        Skip: If the source recorded no trade.
    """
    trades = context.observations.trades
    if not trades:
        message = "the source recorded no completed trade, so no reordering can apply"
        raise Skip(message, source=context.observations.identity.source_id)
    ordering = str(spec.parameter("ordering", "reverse"))
    resequenced = (
        tuple(reversed(trades))
        if ordering == "reverse"
        else tuple(sorted(trades, key=lambda item: (item.symbol, item.trade_id)))
    )
    # The reconstruction places each trade at its own exit instant, which would
    # undo the reordering. So the sequence is imposed by re-stamping the path onto
    # the baseline's own exit instants in their original order: the *set* of
    # instants is unchanged and the *assignment* of P&L to them is what moved.
    view = trade_view(
        context.observations,
        resequenced,
        reconstruction=context.config.trade_reconstruction,
        suffix=f"reorder:{ordering}",
        instants=tuple(sorted(item.exit_time for item in trades)),
    )
    return view.with_warning(_REORDER_WARNING).against(
        baseline_trade_view(context).observations, ordering=ordering
    )


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.influence.trades",
            name="Trade influence",
            family=CheckFamily.TRADE_INFLUENCE,
            kinds=(PerturbationKind.TRADE_SUBSET,),
            requires=("trades",),
            definition=(
                "Withholds the trades an explicitly configured rule selects - the top N "
                "winners, the top N losers, named identifiers, one trade, or a period - "
                "and measures the reconstructed path of what is left."
            ),
            limitations=(
                "The rule and its number are the caller's; nothing here searches for "
                "either. The equity curve is reconstructed from trade records, so the "
                "intra-trade path is absent from every value. A predefined stress test "
                "and one chosen after seeing the result produce identical tables, and "
                "only the recorded provenance separates them."
            ),
        ),
        apply_trade_subset,
    ),
    (
        RobustnessSpec(
            check_id="check.sides.long_short",
            name="Long and short stability",
            family=CheckFamily.SIDE_STABILITY,
            kinds=(PerturbationKind.TRADE_SUBSET,),
            requires=("trades",),
            definition=(
                "Keeps only the trades on the side the caller named, and measures the "
                "reconstructed path of that book alone."
            ),
            limitations=(
                "Reporting each side separately is not a claim that either should be "
                "traded alone: the two books shared capital, exposure and risk limits in "
                "the run that produced them, and neither figure is what that side would "
                "have earned on its own. Nothing here infers that one side is superior, "
                "and no selection follows from the comparison."
            ),
        ),
        apply_trade_subset,
    ),
    (
        RobustnessSpec(
            check_id="check.instruments.symbol",
            name="Instrument attribution",
            family=CheckFamily.INSTRUMENT_SENSITIVITY,
            kinds=(PerturbationKind.TRADE_SUBSET,),
            requires=("trades",),
            definition=(
                "Keeps only the trades in the instruments the caller named, and measures "
                "the reconstructed path of that subset."
            ),
            limitations=(
                "The same caveat as the side split, with more force: instruments in one "
                "portfolio run shared capital and limits, so a single instrument's "
                "reconstructed path is an attribution and not a backtest of that "
                "instrument alone."
            ),
        ),
        apply_trade_subset,
    ),
    (
        RobustnessSpec(
            check_id="check.order.resequence",
            name="Trade order sensitivity",
            family=CheckFamily.TRADE_ORDER_SENSITIVITY,
            kinds=(PerturbationKind.TRADE_REORDER,),
            requires=("trades",),
            definition=(
                "Re-sequences the completed trades under a named ordering and measures "
                "the reconstructed path, as a control on the order-independent statistics."
            ),
            limitations=(
                "This is a control, not a stress test. An order-independent statistic "
                "that moved indicates a defect; an order-dependent one changes by "
                "construction and is not comparable across the scenario."
            ),
        ),
        apply_trade_reorder,
    ),
)
