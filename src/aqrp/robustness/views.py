"""Deriving a perturbed view without touching the thing it was derived from.

Every perturbation in this module reduces to one of three operations, and all
three are here. Nothing in this file computes a statistic - Module 019 does that -
and nothing in it writes to its input.

**A masked view.** Keep the observations a boolean mask selects. Windows,
segments, regimes, sessions and exclusions are all this, differing only in how the
mask was built. The hard part is not the slicing; it is the return that spans a
gap between two retained blocks, and there is no treatment of it that is right for
every question. So there are two, both named on
:class:`~aqrp.robustness.enums.MaskPolicy`, both recorded in the identity, and
neither of them silent. There is deliberately no forward-fill and no
interpolation: both invent observations, and an invented observation in a
robustness test is a number that survives the test because it was manufactured to.

**A trade view.** Keep a subset of the completed trades. This one carries a cost
that has to be stated plainly: **the recorded equity curve is no longer valid.**
The curve is what happened, and what happened included the trade that was
withheld. So a curve is *reconstructed* - the cumulative net P&L of the retained
trades at their exit instants, starting from the source's initial equity - and the
intra-trade path, the unrealised excursion and every equity movement not
attributable to a completed trade are absent from it. Every scenario built this
way carries a warning saying so, and its degradation is computed against a
reference reconstructed the same way, because comparing a rebuilt curve against
the source's recorded one reports the reconstruction as though it were the
perturbation - and the reconstruction is usually the larger of the two.

**A cost-adjusted view.** Scale the recorded cost components by explicit factors,
and charge the increment where it was incurred. The equity curve moves by the
cumulative extra cost at each instant; the trades carry their scaled costs; the
ledger records what it now says. Two properties make this honest. The decisions
are held fixed - which is what re-costing *means*, and is why it can be done
without a replay - and the strategy is therefore not permitted to react to the
change. A rule whose stop distance depends on the spread is a rule whose orders
change when the spread does, and for that one re-runs the engine. Module 014's
``recosting`` module records the same caveat for the same reason, and every
cost-adjusted view here carries it as a warning.

Complexity. Every operation is ``O(n + t)`` in observations and trades: one pass
to build the mask, one to rebuild the columns. Nothing sorts the equity curve and
nothing sorts the timestamps.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.robustness.enums import ExecutionPath, MaskPolicy, TradeReconstruction
from aqrp.robustness.errors import BaselineError
from aqrp.statistics.enums import CostComponent
from aqrp.statistics.observations import CostLedger, Observations, SourceRef

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from numpy.typing import NDArray

    from aqrp.domain.positions import Trade

__all__ = [
    "DerivedView",
    "cost_adjusted_view",
    "mask_view",
    "trade_view",
]

#: What every trade-reconstructed view says about itself. Written once so that
#: ninety scenarios carry one sentence a reader can group on rather than ninety
#: phrasings of it.
RECONSTRUCTION_WARNING = (
    "the equity curve is reconstructed from trade records: it holds the cumulative "
    "net P&L of the retained trades at their exit instants, and the intra-trade path, "
    "the unrealised excursion and any equity movement not attributable to a completed "
    "trade are absent from it"
)

#: What every cost-adjusted and re-costed view says about itself. The same caveat
#: Module 014's re-costing path records, restated where a robustness reader meets
#: it.
RECOSTING_WARNING = (
    "the recorded decisions are held fixed and only their costs move; a rule whose "
    "orders depend on the cost it was charged would have traded differently, and "
    "answering that needs a re-run rather than a re-costing"
)

#: What a gap-spanning return contributes under DROP_SPANNING.
_MASK_WARNING = (
    "the selection leaves {blocks} disconnected block(s); the return spanning each "
    "gap contributes zero and the retained instants keep their own timestamps, so "
    "anything reading elapsed time still sees the whole span"
)

#: A curve needs two points before it has a return.
_MINIMUM_FOR_RETURN = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class DerivedView:
    """One perturbed view of a baseline, and everything true about how it was made.

    Attributes:
        observations: The derived observations. A new object every time; the
            source's arrays are never written to and never aliased in a way that
            would let them be.
        path: How it was produced.
        warnings: What the derivation had to assume, reconstruct or leave out.
        detail: Structured facts about the derivation - how many observations
            survived, how many trades were withheld, what the extra cost came to.
            Recorded on the scenario, so a reader can see the size of the
            perturbation as well as its effect.
        reference: The observations this view should be compared against, when
            that is not the baseline itself. A trade-reconstructed view sets it to
            the baseline reconstructed the same way, so the comparison measures the
            perturbation rather than the reconstruction.

    Example:
        >>> import numpy as np
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> view = DerivedView(observations=series, path=ExecutionPath.BASELINE)
        >>> len(view.observations)
        2
        >>> view.has_reference
        False
    """

    observations: Observations
    path: ExecutionPath
    warnings: tuple[str, ...] = ()
    detail: dict[str, Any] = field(default_factory=dict)
    reference: Observations | None = None

    @property
    def has_reference(self) -> bool:
        """Return whether the view declares its own comparison reference."""
        return self.reference is not None

    @property
    def is_empty(self) -> bool:
        """Return whether the derivation left nothing to measure."""
        return len(self.observations) == 0

    def with_warning(self, warning: str) -> DerivedView:
        """Return a copy carrying one more warning.

        Args:
            warning: The sentence to add.

        Returns:
            A new view; this one is unchanged.
        """
        return replace(self, warnings=(*self.warnings, warning))

    def against(self, reference: Observations, **detail: Any) -> DerivedView:
        """Return a copy declaring what it should be compared against.

        Args:
            reference: The observations the degradation is computed against.
            **detail: Extra structured facts to record about the derivation.

        Returns:
            A new view; this one is unchanged. Used by every derivation whose
            comparison must not be the baseline itself - a reconstructed path is
            compared against the baseline reconstructed the same way, so the
            numbers measure the perturbation rather than the reconstruction.
        """
        return replace(self, reference=reference, detail={**self.detail, **detail})

    def describe(self) -> dict[str, Any]:
        """Return the derivation as a JSON-ready mapping.

        Returns:
            The path, the counts, the warnings and the structured detail. Not the
            columns: they belong to the view, not to a record of it.
        """
        return {
            "path": self.path.value,
            "observations": len(self.observations),
            "trades": len(self.observations.trades),
            "warnings": list(self.warnings),
            "detail": self.detail,
            "has_reference": self.has_reference,
        }


def _derived_identity(source: SourceRef, suffix: str) -> SourceRef:
    """Return the identity a derived view carries.

    Args:
        source: The baseline's identity.
        suffix: A short label naming the derivation.

    Returns:
        A reference whose identifier records that it is derived and from what. A
        derived view that kept the source's identifier unchanged could be measured,
        cached and stored as though it were the source, which is the one confusion
        this whole module exists to prevent.
    """
    return SourceRef(
        source_id=f"{source.source_id}#{suffix}",
        source_version=source.source_version,
        kind=f"{source.kind}:derived",
        name=source.name,
        currency=source.currency,
    )


def _blocks(mask: NDArray[np.bool_]) -> int:
    """Return how many contiguous runs of ``True`` a mask holds.

    Args:
        mask: The selection.

    Returns:
        The block count. One means the selection is a window; more means the
        derived curve will cross a gap, which is what decides whether the mask
        policy matters at all.
    """
    if not bool(mask.any()):
        return 0
    padded = np.concatenate(([False], mask, [False]))
    return int(np.count_nonzero(padded[1:] & ~padded[:-1]))


def mask_view(
    observations: Observations,
    mask: NDArray[np.bool_],
    *,
    policy: MaskPolicy,
    suffix: str,
    keep_trades: bool = True,
) -> DerivedView:
    """Derive the view a boolean selection over the observations produces.

    Args:
        observations: The baseline. Read, never modified.
        mask: One flag per observation; ``True`` keeps it.
        policy: What the return spanning a gap between retained blocks does.
        suffix: A short label naming the derivation, for the derived identity.
        keep_trades: Retain the trades whose exit instant survived the mask. Off
            for a derivation where the trade ledger is not meaningful.

    Returns:
        The view. Under :attr:`~aqrp.robustness.enums.MaskPolicy.DROP_SPANNING`
        the derived curve holds one point per retained observation and its returns
        are exactly the source's returns *inside* the selection - the gap-crossing
        move contributes zero rather than appearing as a jump that never happened.
        Under :attr:`~aqrp.robustness.enums.MaskPolicy.HOLD_FLAT` the full
        timeline is kept and equity is held flat outside the selection, which
        preserves calendar duration at the cost of counting the flat observations
        in every sample size.

    Raises:
        BaselineError: If the mask does not cover every observation. Refused
            rather than broadcast: a mask of the wrong length silently selects the
            wrong observations, and every number derived from it looks reasonable.

    Example:
        >>> import numpy as np
        >>> stamps = np.array(
        ...     ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        ...     dtype="datetime64[ns]",
        ... )
        >>> series = Observations.of(timestamps=stamps, equity=[100.0, 110.0, 99.0, 121.0])
        >>> keep = np.array([True, True, False, True])
        >>> view = mask_view(series, keep, policy=MaskPolicy.DROP_SPANNING, suffix="w")
        >>> len(view.observations)
        3
        >>> view.detail["blocks"]
        2
    """
    rows = len(observations)
    flags = np.asarray(mask, dtype=bool)
    if int(flags.shape[0]) != rows:
        message = "a selection mask must cover every observation"
        raise BaselineError(message, context={"observations": rows, "mask": int(flags.shape[0])})
    kept = int(np.count_nonzero(flags))
    blocks = _blocks(flags)
    identity = _derived_identity(observations.identity, suffix)
    warnings: list[str] = []
    if blocks > 1:
        warnings.append(_MASK_WARNING.format(blocks=blocks))

    if policy is MaskPolicy.HOLD_FLAT:
        equity = _hold_flat(observations.equity, flags)
        timestamps = observations.timestamps
        exposure = (
            None if observations.exposure is None else np.where(flags, observations.exposure, 0.0)
        )
        sessions = observations.session_ids
        initial = observations.initial_equity
    else:
        equity = _compound_in_mask(observations.equity, flags)
        timestamps = observations.timestamps[flags]
        exposure = None if observations.exposure is None else observations.exposure[flags]
        sessions = (
            tuple(np.asarray(observations.session_ids, dtype=object)[flags].tolist())
            if observations.session_ids
            else ()
        )
        initial = float(equity[0]) if equity.shape[0] else observations.initial_equity

    trades: tuple[Trade, ...] = ()
    withheld = 0
    if keep_trades and observations.trades:
        retained = _instant_set(observations.timestamps[flags])
        trades = tuple(
            trade
            for trade in observations.trades
            if np.datetime64(trade.exit_time.replace(tzinfo=None), "ns") in retained
        )
        withheld = len(observations.trades) - len(trades)

    return DerivedView(
        observations=Observations(
            identity=identity,
            timestamps=timestamps,
            equity=equity,
            exposure=exposure,
            trades=trades,
            costs=_ledger_from_trades(trades) if withheld else observations.costs,
            session_ids=sessions,
            initial_equity=initial,
            warnings=observations.warnings,
        ),
        path=ExecutionPath.OBSERVATION_VIEW,
        warnings=tuple(warnings),
        detail={
            "policy": policy.value,
            "observations_kept": kept,
            "observations_dropped": rows - kept,
            "blocks": blocks,
            "trades_kept": len(trades),
            "trades_withheld": withheld,
        },
    )


def _hold_flat(equity: NDArray[np.float64], mask: NDArray[np.bool_]) -> NDArray[np.float64]:
    """Return a curve whose equity moves only across in-mask intervals.

    Args:
        equity: The source curve.
        mask: The selection.

    Returns:
        A curve of the same length. An interval is kept when *both* its endpoints
        are selected: a return from an unselected observation to a selected one
        happened partly outside the selection, and counting it would attribute a
        move to a regime that did not produce it.
    """
    if equity.shape[0] < _MINIMUM_FOR_RETURN:
        return equity.astype(np.float64, copy=True)
    steps = np.diff(equity)
    inside = mask[1:] & mask[:-1]
    return np.concatenate(([equity[0]], equity[0] + np.cumsum(np.where(inside, steps, 0.0))))


def _compound_in_mask(equity: NDArray[np.float64], mask: NDArray[np.bool_]) -> NDArray[np.float64]:
    """Return a curve over the retained observations holding only in-mask returns.

    Args:
        equity: The source curve.
        mask: The selection.

    Returns:
        A curve with one point per retained observation. Each step is the source's
        own step when the two observations were adjacent in the source, and zero
        when they were not - so the derived curve's returns are exactly the
        source's returns inside the selection, and the move across a gap appears
        nowhere.
    """
    kept = np.flatnonzero(mask)
    if kept.shape[0] == 0:
        return np.zeros(0, dtype=np.float64)
    values = equity[kept]
    if kept.shape[0] < _MINIMUM_FOR_RETURN:
        return values.astype(np.float64, copy=True)
    adjacent = np.diff(kept) == 1
    steps = np.where(adjacent, np.diff(values), 0.0)
    return np.concatenate(([values[0]], values[0] + np.cumsum(steps)))


def _instant_set(timestamps: NDArray[np.datetime64]) -> set[np.datetime64]:
    """Return the retained instants as a membership set.

    Args:
        timestamps: The retained instants.

    Returns:
        A set, so filtering ``t`` trades against ``n`` retained instants is
        ``O(n + t)`` rather than ``O(n * t)``.
    """
    return set(timestamps.astype("datetime64[ns]").tolist())


def trade_view(
    observations: Observations,
    trades: Sequence[Trade],
    *,
    reconstruction: TradeReconstruction,
    suffix: str,
    withheld: int = 0,
    instants: Sequence[datetime] | None = None,
) -> DerivedView:
    """Derive the view a change to the trade set produces.

    Args:
        observations: The baseline. Read, never modified.
        trades: The trades to keep, in the order they should be accumulated.
        reconstruction: How the curve is rebuilt.
        suffix: A short label naming the derivation.
        withheld: How many trades were removed, for the record.
        instants: The instants to place the accumulated P&L at, when the caller is
            imposing a sequence rather than reading one. Supplied only by the
            reordering scenario, which needs the *set* of instants unchanged and
            the *assignment* of P&L to them moved. Without it the trades are
            placed at their own exit instants in chronological order, which is
            what every other scenario wants.

    Returns:
        The view, on the reconstructed path. The recorded equity curve cannot be
        reused here: it is what happened, and what happened included the trades
        that were withheld. So the curve is the cumulative net P&L of the retained
        trades at their exit instants, starting from the source's initial equity,
        and the view carries :data:`RECONSTRUCTION_WARNING` saying what that
        leaves out.

        The recorded cost ledger is scaled to the retained trades' own commission
        and slippage, and the components the trade record does not carry - spread,
        impact and fees - are dropped from the recorded set rather than carried
        over unchanged: a cost total that still included the spread of a trade
        which is no longer in the view would be a number describing neither.

    Example:
        >>> import numpy as np
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> view = trade_view(
        ...     series, (), reconstruction=TradeReconstruction.NET_PNL_PATH, suffix="none"
        ... )
        >>> view.is_empty
        True
        >>> view.path.value
        'trade_path'
    """
    kept = tuple(trades)
    identity = _derived_identity(observations.identity, suffix)
    if not kept:
        return DerivedView(
            observations=Observations(
                identity=identity,
                timestamps=np.zeros(0, dtype="datetime64[ns]"),
                equity=np.zeros(0, dtype=np.float64),
                initial_equity=observations.initial_equity,
            ),
            path=ExecutionPath.TRADE_PATH,
            warnings=(RECONSTRUCTION_WARNING, "the selection retained no trade at all"),
            detail={
                "reconstruction": reconstruction.value,
                "trades_kept": 0,
                "trades_withheld": withheld,
            },
        )

    if instants is None:
        stamps = np.array(
            [np.datetime64(trade.exit_time.replace(tzinfo=None), "ns") for trade in kept],
            dtype="datetime64[ns]",
        )
        order = np.argsort(stamps, kind="stable")
        stamps = stamps[order]
        ordered = tuple(kept[int(index)] for index in order)
    else:
        # An imposed sequence. The trades themselves are untouched - re-stamping
        # one would create a record whose exit precedes its entry - and only the
        # order in which their P&L accumulates onto the baseline's own instants
        # moves. That is precisely what an order-sensitivity control means.
        stamps = np.array(
            [np.datetime64(moment.replace(tzinfo=None), "ns") for moment in instants],
            dtype="datetime64[ns]",
        )
        ordered = kept
    start = observations.initial_equity
    equity = np.concatenate(
        (
            [start],
            start + np.cumsum(np.array([trade.net_pnl for trade in ordered], dtype=np.float64)),
        )
    )
    timestamps = np.concatenate((observations.timestamps[:1], stamps))

    commission = math.fsum(trade.commission for trade in ordered)
    slippage = math.fsum(trade.slippage for trade in ordered)
    notional = math.fsum(trade.entry_notional for trade in ordered)
    return DerivedView(
        observations=Observations(
            identity=identity,
            timestamps=timestamps,
            equity=equity,
            trades=ordered,
            costs=CostLedger(
                commission=commission,
                slippage=slippage,
                notional=notional,
                fills=2 * len(ordered),
                recorded=frozenset(
                    {CostComponent.COMMISSION, CostComponent.SLIPPAGE, CostComponent.NOTIONAL}
                ),
            ),
            initial_equity=start,
            warnings=observations.warnings,
        ),
        path=ExecutionPath.TRADE_PATH,
        warnings=(RECONSTRUCTION_WARNING,),
        detail={
            "reconstruction": reconstruction.value,
            "trades_kept": len(ordered),
            "trades_withheld": withheld,
            "net_pnl": float(equity[-1] - start),
        },
    )


def cost_adjusted_view(
    observations: Observations,
    multipliers: Mapping[str, float],
    *,
    suffix: str,
) -> DerivedView:
    """Derive the view an explicit scaling of recorded costs produces.

    Args:
        observations: The baseline. Read, never modified.
        multipliers: Component name to factor, already validated by the
            specification.
        suffix: A short label naming the derivation.

    Returns:
        The view, on the cost-adjusted path. The incremental charge is applied
        where it was incurred: each trade's extra commission and slippage move the
        curve from that trade's exit instant onward, so the drawdown path and the
        return series both reflect *when* the cost was paid rather than only that
        it was.

        The trades in the view carry their scaled costs, so every trade statistic
        Module 019 computes - the win rate, the expectancy, the profit factor - is
        recomputed against the scaled economics rather than against the source's.
        A trade that was net-positive at the recorded cost and net-negative at
        twice it becomes a loss here, which is the whole point of the scenario.

        The view carries :data:`RECOSTING_WARNING`: the decisions are held fixed
        and the strategy could not react.

    Raises:
        BaselineError: If a named component is not in the source's recorded set.
            Refused rather than scaled: a backtest result nets market impact and
            venue fees into its fill prices, so "impact x 2" over one is a
            multiplier on a zero, and the honest answer is that the source never
            measured it.

    Example:
        >>> import numpy as np
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ...     costs=CostLedger(commission=4.0, recorded=frozenset({CostComponent.COMMISSION})),
        ... )
        >>> view = cost_adjusted_view(series, {"commission": 2.0}, suffix="c2")
        >>> view.detail["extra_cost"]
        4.0
    """
    recorded = {component.value for component in observations.costs.recorded}
    unmeasured = sorted(set(multipliers) - recorded)
    if unmeasured:
        message = "the source never recorded a cost component this scenario scales"
        raise BaselineError(
            message,
            context={
                "components": unmeasured,
                "recorded": sorted(recorded),
                "remedy": "supply Module 014 cost breakdowns, or re-cost the order stream",
            },
        )

    ledger = _scaled_ledger(observations.costs, multipliers)
    extra = ledger.total - observations.costs.total
    trades, per_trade = _scaled_trades(observations.trades, multipliers)
    equity = _charge(observations, trades, per_trade, extra)

    return DerivedView(
        observations=Observations(
            identity=_derived_identity(observations.identity, suffix),
            timestamps=observations.timestamps,
            equity=equity,
            exposure=observations.exposure,
            trades=trades,
            costs=ledger,
            session_ids=observations.session_ids,
            initial_equity=observations.initial_equity,
            warnings=observations.warnings,
        ),
        path=ExecutionPath.COST_ADJUSTED,
        warnings=(RECOSTING_WARNING,),
        detail={
            "multipliers": {key: float(multipliers[key]) for key in sorted(multipliers)},
            "baseline_cost": observations.costs.total,
            "scenario_cost": ledger.total,
            "extra_cost": extra,
            "trades_repriced": len(per_trade),
        },
    )


def _scaled_ledger(ledger: CostLedger, multipliers: Mapping[str, float]) -> CostLedger:
    """Return a cost ledger with the named components scaled.

    Args:
        ledger: The recorded costs.
        multipliers: Component name to factor.

    Returns:
        A new ledger. The recorded set is unchanged: scaling a measured component
        leaves it measured, and a component nobody named keeps its recorded value.
    """
    factor = {key: float(value) for key, value in multipliers.items()}
    return CostLedger(
        commission=ledger.commission * factor.get("commission", 1.0),
        spread=ledger.spread * factor.get("spread", 1.0),
        slippage=ledger.slippage * factor.get("slippage", 1.0),
        impact=ledger.impact * factor.get("impact", 1.0),
        fees=ledger.fees * factor.get("fees", 1.0),
        notional=ledger.notional,
        fills=ledger.fills,
        recorded=ledger.recorded,
    )


def _ledger_from_trades(trades: Sequence[Trade]) -> CostLedger:
    """Return the cost ledger a subset of trades supports by itself.

    Args:
        trades: The retained trades.

    Returns:
        Commission, slippage and the traded notional, summed from the trade
        records - and *only* those three in the recorded set.

        The source's ledger cannot be carried over when trades were withheld: it
        totals the whole run, and a cost line covering trades that are no longer in
        the view describes neither the view nor the source. Neither can the spread,
        impact and fee lines be apportioned, because a
        :class:`~aqrp.domain.positions.Trade` does not record them - so they become
        unrecorded here, and Module 019 reports them ``NOT_APPLICABLE`` rather than
        as a zero that would read as free execution.
    """
    if not trades:
        return CostLedger()
    return CostLedger(
        commission=math.fsum(trade.commission for trade in trades),
        slippage=math.fsum(trade.slippage for trade in trades),
        notional=math.fsum(trade.entry_notional for trade in trades),
        fills=2 * len(trades),
        recorded=frozenset(
            {CostComponent.COMMISSION, CostComponent.SLIPPAGE, CostComponent.NOTIONAL}
        ),
    )


def _scaled_trades(
    trades: Sequence[Trade],
    multipliers: Mapping[str, float],
) -> tuple[tuple[Trade, ...], dict[str, float]]:
    """Return the trades with their recorded costs scaled, and the extra per trade.

    Args:
        trades: The completed trades.
        multipliers: Component name to factor.

    Returns:
        The re-costed trades and a mapping from trade identifier to the additional
        cost it now bears.

        Only commission and slippage are scaled, because those are the only two
        components a :class:`~aqrp.domain.positions.Trade` records. A spread or an
        impact multiplier reaches the ledger and the equity curve but not the
        individual trade, and the scenario says so - a trade model that invented a
        per-trade spread would be a second cost model, which Module 014 owns and
        this module refuses to duplicate.
    """
    commission = float(multipliers.get("commission", 1.0))
    slippage = float(multipliers.get("slippage", 1.0))
    if commission == 1.0 and slippage == 1.0:
        return tuple(trades), {}
    scaled: list[Trade] = []
    extra: dict[str, float] = {}
    for trade in trades:
        added = trade.commission * (commission - 1.0) + trade.slippage * (slippage - 1.0)
        scaled.append(
            trade.replace(
                commission=trade.commission * commission,
                slippage=trade.slippage * slippage,
            )
        )
        if added:
            extra[trade.trade_id] = added
    return tuple(scaled), extra


def _charge(
    observations: Observations,
    trades: Sequence[Trade],
    per_trade: Mapping[str, float],
    extra_total: float,
) -> NDArray[np.float64]:
    """Return the equity curve with the incremental cost charged where it was paid.

    Args:
        observations: The baseline.
        trades: The re-costed trades.
        per_trade: Trade identifier to the additional cost it bears.
        extra_total: The whole increment across every component.

    Returns:
        A new curve. Where the trades account for the increment, each trade's
        share is subtracted from its exit instant onward, so the drawdown path
        reflects when the cost was paid. Where they do not - a spread or impact
        multiplier, which no trade record carries - the whole increment is
        subtracted at the last observation, because charging it at an instant the
        source does not support would be inventing a timing that was never
        recorded.
    """
    equity = observations.equity.astype(np.float64, copy=True)
    if equity.shape[0] == 0:
        return equity
    allocated = math.fsum(per_trade.values())
    if per_trade:
        instants = observations.timestamps.astype("datetime64[ns]")
        charge = np.zeros(equity.shape[0], dtype=np.float64)
        for trade in trades:
            amount = per_trade.get(trade.trade_id, 0.0)
            if not amount:
                continue
            moment = np.datetime64(trade.exit_time.replace(tzinfo=None), "ns")
            index = int(np.searchsorted(instants, moment, side="left"))
            if index >= equity.shape[0]:
                index = equity.shape[0] - 1
            charge[index] += amount
        equity -= np.cumsum(charge)
    remainder = extra_total - allocated
    if remainder:
        equity[-1] -= remainder
    return equity
