"""Execution cost, slippage, spread and commission sensitivity.

Four robustness dimensions, two mechanisms, and one rule that governs both:
**this module runs no cost model.** Module 014 owns what trading costs, and a
robustness layer that re-derived a spread would eventually derive a different one
from the execution layer - producing a report whose cost line disagrees with the
equity curve printed beside it, which is worse than a report with no cost line.

**The re-costing path is the honest one, and it is preferred wherever the caller
can supply a stream.** :func:`~aqrp.execution.recosting.recost` re-prices the
*recorded order stream* under a cost model the caller registered. The decisions
are held fixed - same orders, same quantities, same reference prices, same bars -
and only the economics move, which is exactly the comparison somebody meant when
they asked whether a rule survives a doubled spread. It also costs one replay
rather than two, which matters when the replay is ten million bars.

**The multiplier path is the fallback, and it is narrower than it looks.** With no
stream, the only economics available are the ones the source recorded, and a
:class:`~aqrp.domain.positions.Trade` records exactly two: commission and
slippage. A spread, impact or fee multiplier therefore reaches the cost ledger and
the equity curve but not the individual trade - and over a bare
:class:`~aqrp.engine.result.BacktestResult`, which nets impact and venue fees into
its fill prices, those components are not recorded at all and the scenario is
**skipped** with that as its reason. Not scaled-from-zero, which would report a
doubled market impact as costing nothing.

**Neither path lets the strategy react.** A rule whose stop distance depends on the
spread is a rule whose orders change when the spread does, and answering *that*
needs a re-run of Module 013 rather than a re-costing. Module 014's own
``recosting`` module records the caveat; every view produced here carries it as a
warning, because a robustness reader is exactly the person who will otherwise read
the number as stronger than it is.

**Nothing here optimises a multiplier.** There is no function that returns the
spread at which a strategy breaks even, no bisection, no solver, and no code path
that could reach a measurement from inside an applier. "Does this survive +50%
spread" is a question a caller asked; "what spread makes this look best" is a
question the module refuses to be able to answer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.execution.recosting import recost
from aqrp.robustness.enums import CheckFamily, ExecutionPath, PerturbationKind
from aqrp.robustness.perturbations.base import Skip
from aqrp.robustness.spec import RobustnessSpec
from aqrp.robustness.views import (
    RECOSTING_WARNING,
    DerivedView,
    cost_adjusted_view,
)
from aqrp.statistics.enums import CostComponent
from aqrp.statistics.observations import Observations, SourceRef, costs_from_breakdowns

if TYPE_CHECKING:
    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.spec import PerturbationSpec

__all__ = ["CHECKS", "apply_cost_model", "apply_cost_multiplier"]

#: What a re-costed view says about the components a trade record cannot carry.
_PARTIAL_ALLOCATION = (
    "the spread, impact and fee increments are charged at the final observation "
    "because no trade record carries them; the total is exact and its timing is not"
)


def apply_cost_multiplier(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Scale the recorded cost components by the factors the caller named.

    Args:
        spec: Carrying ``multipliers`` - component name to factor, already
            validated as finite and non-negative by the specification.
        context: The baseline.

    Returns:
        The derived view on the cost-adjusted path. Each trade's extra commission
        and slippage move the curve from that trade's exit instant onward, so the
        drawdown path reflects *when* the cost was paid; the components no trade
        record carries are charged at the final observation, and the view says so.

    Raises:
        Skip: If the source never recorded a component the scenario scales. A
            backtest result nets market impact and venue fees into its fill
            prices, so "impact x 2" over one of those is a multiplier on a number
            nobody measured - and a scenario reporting no change would say the
            strategy is insensitive to impact when the truth is that impact was
            never in the result.
    """
    multipliers = dict(spec.parameter("multipliers", {}))
    recorded = context.recorded_costs()
    unmeasured = sorted(set(multipliers) - recorded)
    if unmeasured:
        message = "the source never recorded a cost component this scenario scales"
        raise Skip(
            message,
            components=unmeasured,
            recorded=sorted(recorded),
            remedy="supply Module 014 cost breakdowns, or register an order stream and re-cost",
        )
    view = cost_adjusted_view(
        context.observations, multipliers, suffix=f"cost:{spec.fingerprint()[:12]}"
    )
    untimed = set(multipliers) - {"commission", "slippage"}
    return view.with_warning(_PARTIAL_ALLOCATION) if untimed else view


def apply_cost_model(spec: PerturbationSpec, context: RobustnessContext) -> DerivedView:
    """Re-price the recorded order stream under a caller-supplied cost model.

    Args:
        spec: Carrying ``model_key`` - the name the caller registered the model
            under on the context.
        context: The baseline, with its order stream and cost models.

    Returns:
        The derived view on the re-costed path. The stream is re-priced through
        :func:`~aqrp.execution.recosting.recost`, the difference against the
        baseline's own re-costing is charged to the equity curve at the instant of
        each fill, and the resulting cost ledger carries all five components as
        *recorded* - which is the only route by which market impact and venue fees
        become measurable at all.

        Both re-costings run over one stream, so the report can assert that the
        decisions were held fixed rather than claim it: the two carry the same
        ``stream_digest``, and Module 014 refuses to difference two reports that
        do not.

    Raises:
        Skip: If no order stream was registered, or the named cost model is not
            on the context. Reported rather than falling back to a multiplier: a
            re-costing and a multiplier are different computations, and silently
            substituting one for the other would put a row in a table under a
            heading that misdescribes how it was produced.
    """
    if not context.has_order_stream:
        message = "no recorded order stream was registered, so nothing can be re-costed"
        raise Skip(
            message,
            remedy="extract one with aqrp.execution.recosting.order_stream_from_result",
        )
    stream = context.order_stream
    assert stream is not None  # noqa: S101 - established by has_order_stream
    key = str(spec.parameter("model_key", ""))
    if key not in context.cost_models:
        message = "no cost model was registered under the name this scenario names"
        raise Skip(message, model_key=key, available=sorted(context.cost_models))

    scenario = recost(stream, context.cost_model(key))
    ledger = costs_from_breakdowns([costed.breakdown for costed in scenario.fills])
    charge = _charge_by_fill(context, scenario)
    equity = context.observations.equity.astype(np.float64, copy=True) - charge

    return DerivedView(
        observations=Observations(
            identity=SourceRef(
                source_id=f"{context.observations.identity.source_id}#recost:{key}",
                source_version=context.observations.identity.source_version,
                kind=f"{context.observations.identity.kind}:derived",
                name=context.observations.identity.name,
                currency=context.observations.identity.currency,
            ),
            timestamps=context.observations.timestamps,
            equity=equity,
            exposure=context.observations.exposure,
            trades=context.observations.trades,
            costs=ledger,
            session_ids=context.observations.session_ids,
            initial_equity=context.observations.initial_equity,
            warnings=context.observations.warnings,
        ),
        path=ExecutionPath.RECOSTED,
        warnings=(RECOSTING_WARNING,),
        detail={
            "model_key": key,
            "stream_digest": scenario.stream_digest,
            "cost_digest": scenario.cost_digest,
            "cost_model": scenario.cost_fingerprint,
            "fills": len(scenario),
            "baseline_cost": context.observations.costs.total,
            "scenario_cost": ledger.total,
            "extra_cost": ledger.total - context.observations.costs.total,
            "recorded_components": sorted(component.value for component in CostComponent),
        },
    )


def _charge_by_fill(context: RobustnessContext, report: object) -> np.ndarray:
    """Return the cumulative incremental cost to subtract at each observation.

    Args:
        context: The baseline, for its timeline and its recorded totals.
        report: The scenario's :class:`~aqrp.execution.recosting.RecostReport`.

    Returns:
        A cumulative charge, one entry per observation. Each fill's cost above what
        the source recorded per fill is charged at the observation the fill
        executed on, so the derived drawdown path reflects when the money left
        rather than only that it did.

        The per-fill baseline is the source's recorded total divided by its fill
        count. That is an allocation and it is stated as one: the source records
        commission, spread and slippage as run totals rather than per fill, so an
        exact per-fill difference is not available from a bare result. The
        aggregate is exact either way, and a caller who needs the timing exact
        supplies Module 014 breakdowns for the baseline as well.
    """
    fills = getattr(report, "fills", ())
    instants = context.observations.timestamps.astype("datetime64[ns]")
    charge = np.zeros(context.observations.equity.shape[0], dtype=np.float64)
    if charge.shape[0] == 0 or not fills:
        return charge
    recorded_total = context.observations.costs.total
    recorded_fills = context.observations.costs.fills or len(fills)
    per_fill = recorded_total / recorded_fills if recorded_fills else 0.0
    for costed in fills:
        moment = np.datetime64(costed.fill.timestamp.replace(tzinfo=None), "ns")
        index = min(int(np.searchsorted(instants, moment, side="left")), charge.shape[0] - 1)
        charge[index] += costed.breakdown.total_cost - per_fill
    return np.cumsum(charge)


#: The checks this module registers, as specification and applier pairs.
CHECKS = (
    (
        RobustnessSpec(
            check_id="check.cost.multiplier",
            name="Execution cost sensitivity",
            family=CheckFamily.COST_SENSITIVITY,
            kinds=(PerturbationKind.COST_MULTIPLIER,),
            requires=("costs",),
            definition=(
                "Scales the recorded cost components by the explicit factors the caller "
                "named and charges the increment where it was incurred."
            ),
            limitations=(
                "Only components the source recorded can be scaled; a component it did "
                "not record is skipped rather than scaled from zero. The decisions are "
                "held fixed, so a rule whose orders depend on the cost it was charged "
                "would have traded differently. Nothing here searches for a multiplier."
            ),
        ),
        apply_cost_multiplier,
    ),
    (
        RobustnessSpec(
            check_id="check.cost.slippage",
            name="Slippage sensitivity",
            family=CheckFamily.SLIPPAGE_SENSITIVITY,
            kinds=(PerturbationKind.COST_MULTIPLIER,),
            requires=("costs",),
            definition=(
                "Scales the recorded slippage by the explicit factors the caller named - "
                "1.0, 1.25, 1.5, 2.0 or any others - and measures each."
            ),
            limitations=(
                "The scenarios are the caller's list and the module does not rank them; "
                "a table of four multipliers is four measurements, not an ordering."
            ),
        ),
        apply_cost_multiplier,
    ),
    (
        RobustnessSpec(
            check_id="check.cost.spread",
            name="Spread sensitivity",
            family=CheckFamily.SPREAD_SENSITIVITY,
            kinds=(PerturbationKind.COST_MULTIPLIER, PerturbationKind.COST_MODEL),
            requires=("costs",),
            definition=(
                "Scales the recorded spread cost, or re-prices the recorded order stream "
                "under a caller-supplied cost model that widens it."
            ),
            limitations=(
                "A bare backtest result records a spread line but no per-trade spread, so "
                "a multiplier's increment is exact in total and approximate in timing. "
                "The re-costing path is exact in both and needs an order stream."
            ),
        ),
        apply_cost_multiplier,
    ),
    (
        RobustnessSpec(
            check_id="check.cost.commission",
            name="Commission and fee sensitivity",
            family=CheckFamily.COMMISSION_SENSITIVITY,
            kinds=(PerturbationKind.COST_MULTIPLIER,),
            requires=("costs",),
            definition=(
                "Scales the recorded commission, and where the source recorded them the "
                "venue fees, by the explicit factors the caller named."
            ),
            limitations=(
                "Venue fees reach a result only through Module 014 cost breakdowns; over "
                "a bare backtest result a fee multiplier is skipped rather than applied "
                "to a zero."
            ),
        ),
        apply_cost_multiplier,
    ),
    (
        RobustnessSpec(
            check_id="check.cost.recost",
            name="Re-costing under a supplied model",
            family=CheckFamily.COST_SENSITIVITY,
            kinds=(PerturbationKind.COST_MODEL,),
            requires=("order_stream", "cost_model"),
            definition=(
                "Re-prices the recorded order stream through Module 014 under a cost "
                "model the caller registered, holding every decision fixed, and charges "
                "the difference to the equity curve at the instant of each fill."
            ),
            limitations=(
                "It cannot say what the rule would have DONE under different costs - only "
                "what its recorded decisions would have cost. A strategy whose stop "
                "distances depend on the spread needs a re-run of the engine, not a "
                "re-costing. The per-fill baseline is allocated from the source's run "
                "totals unless Module 014 breakdowns were supplied for the baseline too."
            ),
        ),
        apply_cost_model,
    ),
)
