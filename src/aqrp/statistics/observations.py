"""The normalised view of a completed result, and the adapters that build it.

Module 019 measures results it did not produce. It could read a
:class:`~aqrp.engine.result.BacktestResult` directly, and for a backtest it does -
but a live account's equity curve, a portfolio projection and a re-costed order
stream are all things that will eventually need measuring, and a metric written
against one concrete result type has to be rewritten for each.

So every metric reads an :class:`Observations`: a chronological equity curve, an
optional exposure column, the completed trades, and whatever execution economics
the source actually recorded. Nothing here computes a statistic; this module's
whole job is to say precisely what the source contained.

Four properties hold.

**Chronological order is preserved and never restored.** Timestamps that are not
non-decreasing are refused rather than sorted. A statistics engine that sorted its
input would produce numbers describing a series that exists nowhere, and every one
of them would look reasonable.

**What was not recorded is absent, not zero.** :class:`CostLedger` carries the set
of components the source actually recorded. A backtest result records commission,
spread and slippage; market impact and venue fees reach a result only when a
caller supplies Module 014's re-costed breakdowns. An impact line of ``0.00`` on a
report whose source never measured impact is a lie that costs money.

**Trades are the domain's, not a copy.** The record measured is
:class:`~aqrp.domain.positions.Trade` - the same object the engine produced, with
its own net-of-cost P&L, its side, its exit reason and its duration. There is no
second trade model here to drift away from it.

**The identity travels with the numbers.** An :class:`Observations` knows which
result it came from and which version of it, so a performance report can be joined
back to the run that produced it rather than asserted to belong to it.

Complexity. Construction is ``O(n + t)`` in observations and trades: one
validation pass over the timestamps and one over the trades. The adapters copy
nothing that the source already holds as a column.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.statistics.enums import CostComponent
from aqrp.statistics.errors import SourceUnusableError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from aqrp.domain.positions import Trade
    from aqrp.engine.result import BacktestResult
    from aqrp.execution.costing import CostBreakdown

__all__ = [
    "SOURCE_ID_PREFIX",
    "CostLedger",
    "Observations",
    "SourceRef",
    "costs_from_breakdowns",
    "observations_from_backtest",
]

#: Prefix on a source identifier this package derives for itself, so that one
#: appearing in a log line is recognisable without its column name.
SOURCE_ID_PREFIX: Final[str] = "src-"

#: Nanoseconds in a second, for turning a ``datetime64[ns]`` span into seconds.
_NANOSECONDS: Final[float] = 1e9

#: A span needs two observations; one instant covers no time.
_MINIMUM_FOR_SPAN: Final[int] = 2

#: What a backtest result cannot tell a cost report by itself.
_UNRECORDED_COMPONENTS: Final[str] = (
    "market impact and venue fees were not recorded by the source; "
    "supply Module 014 cost breakdowns to measure them"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceRef:
    """Which result was measured, and which version of it.

    Attributes:
        source_id: A stable identifier for the result. A backtest's run
            fingerprint, or a digest derived from the observations themselves for
            a curve supplied directly.
        source_version: Which build or run of it. Separate from the identifier for
            the reason Module 017 separates them: two runs of one request that
            differ are two versions of one thing, and a report keyed on the
            identifier alone would serve the older one.
        kind: What produced it - ``backtest``, ``series``, or a caller's own name.
        name: The result's label, for a human reader.
        currency: The currency every monetary figure is expressed in.

    Example:
        >>> ref = SourceRef(source_id="run-abc", source_version="1", kind="backtest")
        >>> str(ref)
        'backtest run-abc @ 1'
    """

    source_id: str
    source_version: str = ""
    kind: str = "series"
    name: str = ""
    currency: str = "USD"

    def describe(self) -> dict[str, Any]:
        """Return the reference as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "source_id": self.source_id,
            "source_version": self.source_version,
            "kind": self.kind,
            "name": self.name,
            "currency": self.currency,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.kind} {self.source_id} @ {self.source_version or 'unversioned'}"


@dataclass(frozen=True, slots=True, kw_only=True)
class CostLedger:
    """What trading actually cost, as the source recorded it.

    Attributes:
        commission: The broker's charge, summed.
        spread: The cost of crossing the spread, summed.
        slippage: Execution drift, summed.
        impact: The size-driven price component, summed.
        fees: Every non-broker charge, summed.
        notional: The traded notional the cost ratios are expressed against.
        fills: How many executed legs the totals cover.
        recorded: Which components the source actually recorded. A component
            absent from this set is reported ``NOT_APPLICABLE``, never ``0.00``.

    Example:
        >>> ledger = CostLedger(
        ...     commission=10.0,
        ...     spread=4.0,
        ...     slippage=2.0,
        ...     fills=8,
        ...     recorded=frozenset(
        ...         {
        ...             CostComponent.COMMISSION,
        ...             CostComponent.SPREAD,
        ...             CostComponent.SLIPPAGE,
        ...         }
        ...     ),
        ... )
        >>> ledger.total
        16.0
        >>> ledger.has(CostComponent.IMPACT)
        False
    """

    commission: float = 0.0
    spread: float = 0.0
    slippage: float = 0.0
    impact: float = 0.0
    fees: float = 0.0
    notional: float = 0.0
    fills: int = 0
    recorded: frozenset[CostComponent] = frozenset()

    def has(self, component: CostComponent) -> bool:
        """Return whether the source recorded one component.

        Args:
            component: The component.

        Returns:
            ``True`` when the source measured it.
        """
        return component in self.recorded

    @property
    def total(self) -> float:
        """Return every recorded cost, summed.

        Returns:
            The sum of the recorded components only. An unrecorded component
            contributes nothing because it is not there, and the report says which
            components the total covers rather than implying it covers all five.
        """
        lines = {
            CostComponent.COMMISSION: self.commission,
            CostComponent.SPREAD: self.spread,
            CostComponent.SLIPPAGE: self.slippage,
            CostComponent.IMPACT: self.impact,
            CostComponent.FEES: self.fees,
        }
        return math.fsum(value for name, value in lines.items() if name in self.recorded)

    @property
    def is_empty(self) -> bool:
        """Return whether the source recorded no cost component at all."""
        return not (self.recorded - {CostComponent.NOTIONAL})

    def amount(self, component: CostComponent) -> float | None:
        """Return one component's total.

        Args:
            component: The component.

        Returns:
            The amount, or ``None`` when the source did not record it.
        """
        if component not in self.recorded:
            return None
        return {
            CostComponent.COMMISSION: self.commission,
            CostComponent.SPREAD: self.spread,
            CostComponent.SLIPPAGE: self.slippage,
            CostComponent.IMPACT: self.impact,
            CostComponent.FEES: self.fees,
            CostComponent.NOTIONAL: self.notional,
        }[component]

    def describe(self) -> dict[str, Any]:
        """Return the ledger as a JSON-ready mapping.

        Returns:
            Every line, the total and the recorded set - the last so a reader can
            tell an unmeasured component from a measured zero.
        """
        return {
            "commission": self.commission,
            "spread": self.spread,
            "slippage": self.slippage,
            "impact": self.impact,
            "fees": self.fees,
            "notional": self.notional,
            "fills": self.fills,
            "total": self.total,
            "recorded": sorted(component.value for component in self.recorded),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Observations:
    """A completed result, normalised into what a metric reads.

    Attributes:
        identity: Which result this is.
        timestamps: One instant per observation, UTC, ``datetime64[ns]``, in
            non-decreasing order.
        equity: Account worth at each instant.
        exposure: Gross notional held at each instant, or ``None`` when the source
            did not record it.
        trades: Completed round trips, in closing order.
        costs: What trading cost, as recorded.
        session_ids: A caller-supplied session label per observation, or ``None``.
            Not derived here: a session boundary belongs to a venue's calendar,
            which this package does not own and will not invent.
        initial_equity: What the account started with. Taken from the first
            observation when omitted.
        warnings: What the adapter had to note about the source.

    Example:
        >>> import numpy as np
        >>> series = Observations.of(
        ...     timestamps=np.array(
        ...         ["2026-01-01", "2026-01-02", "2026-01-03"], dtype="datetime64[ns]"
        ...     ),
        ...     equity=[100.0, 110.0, 105.0],
        ... )
        >>> len(series)
        3
        >>> series.final_equity
        105.0
        >>> series.has_trades
        False
    """

    identity: SourceRef
    timestamps: NDArray[np.datetime64]
    equity: NDArray[np.float64]
    exposure: NDArray[np.float64] | None = None
    trades: tuple[Trade, ...] = ()
    costs: CostLedger = field(default_factory=CostLedger)
    session_ids: tuple[str, ...] = ()
    initial_equity: float = 0.0
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Check the columns agree and the series runs forwards.

        Raises:
            SourceUnusableError: If the columns disagree in length, the timestamps
                are not non-decreasing, or the session labels do not cover every
                observation. Refused rather than repaired: sorting the input would
                produce statistics describing a series nobody has.
        """
        rows = int(self.equity.shape[0])
        if int(self.timestamps.shape[0]) != rows:
            message = "the equity curve and its timestamps must be the same length"
            raise SourceUnusableError(
                message,
                context={"equity": rows, "timestamps": int(self.timestamps.shape[0])},
            )
        if self.exposure is not None and int(self.exposure.shape[0]) != rows:
            message = "the exposure column must cover every observation"
            raise SourceUnusableError(
                message, context={"equity": rows, "exposure": int(self.exposure.shape[0])}
            )
        if self.session_ids and len(self.session_ids) != rows:
            message = "the session labels must cover every observation"
            raise SourceUnusableError(
                message, context={"equity": rows, "session_ids": len(self.session_ids)}
            )
        if rows > 1:
            ordinals = self.timestamps.astype("datetime64[ns]").astype("int64")
            if bool(np.any(np.diff(ordinals) < 0)):
                message = "observations must be in chronological order"
                raise SourceUnusableError(
                    message, context={"observations": rows, "source": self.identity.source_id}
                )
        if not self.initial_equity and rows:
            object.__setattr__(self, "initial_equity", float(self.equity[0]))

    @classmethod
    def of(
        cls,
        *,
        timestamps: NDArray[np.datetime64],
        equity: Sequence[float] | NDArray[np.float64],
        **overrides: Any,
    ) -> Observations:
        """Build observations from a bare equity curve.

        Args:
            timestamps: One instant per observation.
            equity: Account worth at each instant.
            **overrides: Any other field. ``identity`` is derived from the columns
                when omitted, so that a curve supplied directly still has a stable,
                content-addressed identifier and can be cached.

        Returns:
            The observations.

        Raises:
            SourceUnusableError: If the columns disagree or the series runs
                backwards.

        Example:
            >>> import numpy as np
            >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
            >>> Observations.of(timestamps=stamps, equity=[1.0, 2.0]).identity.kind
            'series'
        """
        values = np.asarray(equity, dtype=np.float64)
        stamps = np.asarray(timestamps, dtype="datetime64[ns]")
        if "identity" not in overrides:
            overrides["identity"] = SourceRef(
                source_id=f"{SOURCE_ID_PREFIX}{_digest_columns(stamps, values)}",
                source_version="1",
                kind="series",
            )
        return cls(timestamps=stamps, equity=values, **overrides)

    def __len__(self) -> int:
        """Return how many observations the series holds."""
        return int(self.equity.shape[0])

    def __bool__(self) -> bool:
        """Return whether the series holds any observation."""
        return len(self) > 0

    @property
    def final_equity(self) -> float:
        """Return equity at the last observation, or ``0.0`` for an empty series."""
        return float(self.equity[-1]) if len(self) else 0.0

    @property
    def net_pnl(self) -> float:
        """Return the change in equity over the whole series."""
        return self.final_equity - self.initial_equity if len(self) else 0.0

    @property
    def has_trades(self) -> bool:
        """Return whether the source recorded any completed trade."""
        return bool(self.trades)

    @property
    def has_exposure(self) -> bool:
        """Return whether the source recorded an exposure column."""
        return self.exposure is not None

    @property
    def has_costs(self) -> bool:
        """Return whether the source recorded any cost component."""
        return not self.costs.is_empty

    @property
    def has_sessions(self) -> bool:
        """Return whether the caller supplied session labels."""
        return bool(self.session_ids)

    def start(self) -> datetime | None:
        """Return the first instant, or ``None`` for an empty series.

        Returns:
            A timezone-aware UTC datetime.
        """
        return self._instant(0)

    def end(self) -> datetime | None:
        """Return the last instant, or ``None`` for an empty series.

        Returns:
            A timezone-aware UTC datetime.
        """
        return self._instant(len(self) - 1) if len(self) else None

    def _instant(self, index: int) -> datetime | None:
        """Return one observation's instant as a UTC datetime.

        Args:
            index: The observation index.

        Returns:
            The instant, or ``None`` when the index is outside the series.
        """
        if index < 0 or index >= len(self):
            return None
        moment = self.timestamps[index].astype("datetime64[us]").astype(object)
        if not isinstance(moment, datetime):
            return None
        return moment.replace(tzinfo=UTC)

    def elapsed_seconds(self) -> float:
        """Return the wall-clock span the observations cover.

        Returns:
            Seconds between the first and last instant, or ``0.0`` for a series
            with fewer than two observations.
        """
        if len(self) < _MINIMUM_FOR_SPAN:
            return 0.0
        ordinals = self.timestamps.astype("datetime64[ns]").astype("int64")
        return float(int(ordinals[-1]) - int(ordinals[0])) / _NANOSECONDS

    def content_digest(self) -> str:
        """Return a digest over the measured columns.

        Returns:
            A hex digest over the timestamps, the equity, the exposure column, the
            trade identifiers and the recorded costs. This is what makes a cache
            key safe: two observation sets that differ anywhere a metric can read
            produce different digests.
        """
        return hash_value(
            {
                "columns": _digest_columns(self.timestamps, self.equity),
                "exposure": _digest_array(self.exposure),
                "trades": [trade.trade_id for trade in self.trades],
                "costs": self.costs.describe(),
                "sessions": list(self.session_ids),
                "initial_equity": self.initial_equity,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of what the source contained.

        Returns:
            The identity, the counts, the bounds and which optional inputs were
            present. Deliberately a description of the *inputs*: a reader who
            wants the numbers reads the performance result.
        """
        start = self.start()
        end = self.end()
        return {
            "identity": self.identity.describe(),
            "observations": len(self),
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "elapsed_seconds": self.elapsed_seconds(),
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "trades": len(self.trades),
            "has_exposure": self.has_exposure,
            "has_costs": self.has_costs,
            "has_sessions": self.has_sessions,
            "costs": self.costs.describe(),
            "warnings": list(self.warnings),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"Observations(source={self.identity.source_id!r}, "
            f"observations={len(self)}, trades={len(self.trades)})"
        )


def _digest_array(values: NDArray[Any] | None) -> str:
    """Return a digest over one array, or the empty string for ``None``.

    Args:
        values: The array.

    Returns:
        A hex digest over the array's bytes and dtype.
    """
    if values is None:
        return ""
    return hash_value(
        {"dtype": str(values.dtype), "bytes": np.ascontiguousarray(values).tobytes().hex()}
    )


def _digest_columns(
    timestamps: NDArray[np.datetime64],
    equity: NDArray[np.float64],
) -> str:
    """Return a digest over the two mandatory columns.

    Args:
        timestamps: The instants.
        equity: The equity curve.

    Returns:
        A hex digest. Over the raw bytes rather than a rounded rendering, because
        two curves that differ in the last bit are two different curves and a
        cache must not confuse them.
    """
    return hash_value({"timestamps": _digest_array(timestamps), "equity": _digest_array(equity)})


def costs_from_breakdowns(breakdowns: Sequence[CostBreakdown]) -> CostLedger:
    """Return a cost ledger from Module 014's recorded breakdowns.

    Args:
        breakdowns: The per-fill breakdowns, from
            :func:`~aqrp.execution.recosting.recost` or from a caller that
            recorded them during a run.

    Returns:
        The ledger, with all five components and the traded notional marked as
        recorded. This is the only path by which market impact and venue fees
        reach a performance report, because the backtest result's fill ledger nets
        them out of its three columns.

        Nothing is recomputed. Every figure is the sum of what the breakdowns
        already say; this package analyses recorded economics and does not run a
        second cost model over them.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.execution.costing import CostBreakdown
        >>> ledger = costs_from_breakdowns(
        ...     [
        ...         CostBreakdown(
        ...             symbol="X",
        ...             side=Side.BUY,
        ...             quantity=2.0,
        ...             contract_size=1.0,
        ...             reference_price=100.0,
        ...             executable_price=100.05,
        ...             fill_price=100.08,
        ...             half_spread=0.05,
        ...             slippage_points=0.02,
        ...             impact_points=0.01,
        ...             commission=1.5,
        ...         )
        ...     ]
        ... )
        >>> ledger.fills
        1
        >>> round(ledger.total, 6)
        1.66
    """
    return CostLedger(
        commission=math.fsum(item.commission for item in breakdowns),
        spread=math.fsum(item.spread_cost for item in breakdowns),
        slippage=math.fsum(item.slippage_cost for item in breakdowns),
        impact=math.fsum(item.impact_cost for item in breakdowns),
        fees=math.fsum(item.fee_total for item in breakdowns),
        notional=math.fsum(abs(item.notional) for item in breakdowns),
        fills=len(breakdowns),
        recorded=frozenset(CostComponent),
    )


def observations_from_backtest(
    result: BacktestResult,
    *,
    breakdowns: Sequence[CostBreakdown] | None = None,
    session_ids: Sequence[str] = (),
) -> Observations:
    """Return the normalised view of a completed backtest.

    Args:
        result: The completed run. Read, never modified: nothing in this package
            writes to a result, and nothing in it re-runs one.
        breakdowns: Module 014 breakdowns for the same run, when the caller has
            them. Supplied explicitly because a backtest's fill ledger records
            commission, spread and slippage and nets impact and fees away; without
            these, impact and fees are reported ``NOT_APPLICABLE`` rather than
            zero.
        session_ids: A session label per observation, when the caller has labelled
            the replay. Sessions are Module 008's; this package will not derive
            them and will not guess a venue.

    Returns:
        The observations. The equity curve, the exposure column and the trades are
        the result's own; the traded notional is summed from the trades, because
        an executed leg records no contract size and a notional without one is
        wrong by the contract multiplier.

    Raises:
        SourceUnusableError: If the result's columns disagree or its equity curve
            runs backwards - which would mean the engine produced something it
            asserts it cannot.
    """
    equity = result.equity
    trades = tuple(result.trades.trades())
    ledger = (
        costs_from_breakdowns(breakdowns)
        if breakdowns is not None
        else _costs_from_result(result, trades)
    )
    warnings = tuple(f"source: {item}" for item in result.warnings)
    if breakdowns is None:
        warnings = (*warnings, _UNRECORDED_COMPONENTS)
    return Observations(
        identity=SourceRef(
            source_id=result.fingerprint,
            source_version=result.manifest.engine_version,
            kind="backtest",
            name=result.name,
            currency=result.metrics.currency,
        ),
        timestamps=equity.timestamps,
        equity=equity.equity,
        exposure=equity.exposure,
        trades=trades,
        costs=ledger,
        session_ids=tuple(session_ids),
        initial_equity=result.initial_equity,
        warnings=warnings,
    )


def _costs_from_result(result: BacktestResult, trades: Sequence[Trade]) -> CostLedger:
    """Return the cost ledger a backtest result carries by itself.

    Args:
        result: The completed run.
        trades: Its completed trades, already extracted.

    Returns:
        Commission, spread and slippage from the fill ledger - the three the
        engine reconciles against the account - plus the traded notional summed
        from the trades. Impact and fees are absent from the recorded set, because
        the source did not measure them.
    """
    totals = result.fills.totals()
    recorded = {CostComponent.COMMISSION, CostComponent.SPREAD, CostComponent.SLIPPAGE}
    notional = 0.0
    if trades:
        notional = math.fsum(
            trade.entry_notional + abs(trade.exit_price * trade.quantity * trade.contract_size)
            for trade in trades
        )
        recorded.add(CostComponent.NOTIONAL)
    return CostLedger(
        commission=totals["commission"],
        spread=totals["spread"],
        slippage=totals["slippage"],
        notional=notional,
        fills=len(result.fills),
        recorded=frozenset(recorded),
    )
