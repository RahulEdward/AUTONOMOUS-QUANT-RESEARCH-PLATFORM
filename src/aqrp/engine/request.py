"""One backtest, fully specified.

A :class:`BacktestRequest` carries **one** strategy and **one** configuration.
The engine executes exactly what it receives and returns one result. N
strategies are N requests, submitted by a caller that owns the loop and records
what it tried - which is the whole of ADR-0017 expressed as a type.

Everything that can change a number is on this object and nothing that can
change a number is anywhere else. There is no ambient configuration the engine
reads, no global default that a deployment could have altered, and no setting
that lives in a file rather than in the request. That is a deliberate departure
from how the rest of the platform is configured: a study's parameters must be
*in* the study, because a result whose parameters came from the environment
cannot be reproduced from its record.

**Alignment.** A request may carry several instruments whose bars do not line
up. :func:`align_dataset` builds the union of every timestamp, projects each
instrument onto it, and marks the instants at which each one actually printed a
bar. A symbol that was not trading is readable - its last known price - and not
tradeable, which is the honest treatment of a holiday on one venue.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.determinism import validate_seed
from aqrp.engine.costs import CostModel
from aqrp.engine.enums import EndOfDataPolicy, FillTiming, IndicatorMode, IntrabarPolicy
from aqrp.engine.errors import EngineConfigurationError, MarketDataError
from aqrp.engine.execution import ImmediateExecutionModel
from aqrp.engine.metrics import TRADING_DAYS_PER_YEAR
from aqrp.engine.protocols import describe_observer
from aqrp.engine.risk import RiskControls
from aqrp.engine.sizing import FixedQuantitySizer
from aqrp.engine.specs import TradingSpec

if TYPE_CHECKING:
    from collections.abc import Mapping

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk

__all__ = ["AlignedDataset", "BacktestRequest", "align_dataset"]


@dataclass(frozen=True, slots=True, kw_only=True)
class AlignedDataset:
    """Several instruments projected onto one replay timeline.

    Attributes:
        timeline: Every instant the replay visits, sorted and unique.
        chunks: Each instrument's bars on that timeline. Instants at which an
            instrument did not trade carry its last known bar.
        alive: Per instrument, whether it printed a bar at each instant.
        rows: How many bars each instrument originally had.
        source_index: Per instrument, the row of its *original* series that each
            timeline instant maps to. What projects a computed indicator column
            onto the timeline without recomputing it.
    """

    timeline: NDArray[np.datetime64]
    chunks: dict[str, BarChunk]
    alive: dict[str, NDArray[np.bool_]]
    rows: dict[str, int]
    source_index: dict[str, NDArray[np.intp]]

    def __len__(self) -> int:
        """Return how many instants the replay visits."""
        return int(self.timeline.shape[0])

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the instruments, sorted."""
        return tuple(sorted(self.chunks))

    @property
    def span(self) -> tuple[str, str] | None:
        """Return the first and last instant as ISO strings, or ``None`` if empty."""
        if not len(self):
            return None
        return (
            str(np.datetime_as_string(self.timeline[0], unit="s")),
            str(np.datetime_as_string(self.timeline[-1], unit="s")),
        )

    def project(self, symbol: str, values: NDArray[Any]) -> NDArray[Any]:
        """Map a column computed on an instrument's own bars onto the timeline.

        Args:
            symbol: The instrument.
            values: One value per original bar.

        Returns:
            One value per timeline instant, carrying the last known value
            through instants at which the instrument did not trade.

        Raises:
            MarketDataError: If the column is not aligned with the instrument's
                original series.
        """
        expected = self.rows[symbol]
        if values.shape[0] != expected:
            message = "a computed column must have one value per original bar"
            raise MarketDataError(
                message,
                context={"symbol": symbol, "values": int(values.shape[0]), "bars": expected},
            )
        return values[self.source_index[symbol]]


def align_dataset(data: Mapping[str, BarChunk]) -> AlignedDataset:
    """Project several instruments onto one replay timeline.

    Args:
        data: Bars keyed by symbol.

    Returns:
        The aligned dataset.

    Raises:
        MarketDataError: If any series is empty, unsorted or holds duplicate
            timestamps. Each is refused rather than repaired: a duplicate
            instant makes "the price now" ambiguous, and an engine that picked
            one would produce a result that depended on which.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> a = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 1.0],
        ... )
        >>> b = BarChunk.from_arrays(
        ...     ["2026-01-02"],
        ...     [9.0],
        ...     [9.0],
        ...     [9.0],
        ...     [9.0],
        ...     [1.0],
        ... )
        >>> aligned = align_dataset({"A": a, "B": b})
        >>> len(aligned)
        2
        >>> aligned.alive["B"].tolist()
        [False, True]
    """
    if not data:
        message = "a backtest needs at least one instrument"
        raise MarketDataError(message)

    for symbol in sorted(data):
        chunk = data[symbol]
        if not len(chunk):
            message = "an instrument in the request has no bars"
            raise MarketDataError(message, context={"symbol": symbol})
        if not chunk.is_strictly_sorted:
            message = "bars must be strictly increasing in time"
            raise MarketDataError(
                message,
                context={
                    "symbol": symbol,
                    "sorted": chunk.is_sorted,
                    "hint": "duplicate timestamps make 'the price now' ambiguous",
                },
            )

    timeline = np.unique(
        np.concatenate([data[symbol].timestamps for symbol in sorted(data)])
    ).astype("datetime64[ns]")

    chunks: dict[str, BarChunk] = {}
    alive: dict[str, NDArray[np.bool_]] = {}
    rows: dict[str, int] = {}
    source_index: dict[str, NDArray[np.intp]] = {}

    for symbol in sorted(data):
        chunk = data[symbol]
        # The index of the most recent bar at or before each timeline instant.
        # `-1` means the instrument had not started trading yet; clipping to 0
        # keeps the projection in bounds and `alive` records that the row is not
        # real, so nothing trades against a bar that did not exist.
        position = np.searchsorted(chunk.timestamps, timeline, side="right") - 1
        started = position >= 0
        index = np.clip(position, 0, None).astype(np.intp)
        chunks[symbol] = chunk.take(index)
        alive[symbol] = started & (chunk.timestamps[index] == timeline)
        rows[symbol] = len(chunk)
        source_index[symbol] = index

    return AlignedDataset(
        timeline=timeline, chunks=chunks, alive=alive, rows=rows, source_index=source_index
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class BacktestRequest:
    """One strategy, one configuration, one backtest.

    Attributes:
        data: Bars keyed by symbol. At least one instrument.
        strategy: The rule to execute. Validated against the protocol before the
            run starts.
        specs: Trading terms per symbol. A symbol without one gets a generic
            specification and the result says so, because an unstated contract
            size silently makes a price move worth one currency unit.
        initial_balance: Starting cash.
        currency: Currency every monetary figure is expressed in.
        execution: How orders are matched against bars.
        costs: Spread, slippage and commission.
        sizer: How a decision becomes a quantity.
        risk: Limits every order passes before submission.
        observers: Objects told about every fill and every mark, satisfying
            :class:`~aqrp.engine.protocols.PortfolioObserver`. They are told,
            never asked: the engine ignores their return values and calls
            nothing that could change a fill. Module 015's portfolio engine
            attaches here
            (`ADR-0021 <../../../docs/adr/0021-the-engine-notifies-a-portfolio-observer.md>`_).
        fill_timing: When an order the strategy submits may first execute.
        intrabar: How a bar reaching both the stop and the target is resolved.
        end_of_data: What happens to positions when the series runs out.
        indicator_mode: Where indicator and feature values come from.
        indicators: Indicators to compute, by name or ``(name, parameters)``.
        features: Features to compute, in Module 011's shorthand.
        seed: Root seed for any stochastic component.
        periods_per_year: Annualisation convention for the metrics.
        risk_free_rate: Annual risk-free rate for the ratios, as a fraction.
        name: Human-readable label carried onto the result.
        metadata: Free-form annotations carried onto the result.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> class Flat:
        ...     strategy_id = "flat"
        ...     version = "1.0.0"
        ...
        ...     def on_bar(self, context): ...
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 2.0],
        ...     [1.0, 1.0],
        ... )
        >>> request = BacktestRequest(data={"X": chunk}, strategy=Flat())
        >>> request.symbols
        ('X',)
        >>> request.spec_for("X").symbol
        'X'
    """

    data: Mapping[str, BarChunk]
    strategy: Any
    specs: Mapping[str, TradingSpec] = field(default_factory=dict)
    initial_balance: float = 100_000.0
    currency: str = "USD"
    execution: Any = field(default_factory=ImmediateExecutionModel)
    costs: CostModel = field(default_factory=CostModel.frictionless)
    sizer: Any = field(default_factory=FixedQuantitySizer)
    risk: RiskControls = field(default_factory=RiskControls.default)
    observers: tuple[Any, ...] = ()
    fill_timing: FillTiming = FillTiming.NEXT_BAR_OPEN
    intrabar: IntrabarPolicy = IntrabarPolicy.WORST_CASE
    end_of_data: EndOfDataPolicy = EndOfDataPolicy.CLOSE
    indicator_mode: IndicatorMode = IndicatorMode.PRECOMPUTED
    indicators: tuple[Any, ...] = ()
    features: tuple[Any, ...] = ()
    seed: int = 0
    periods_per_year: int = TRADING_DAYS_PER_YEAR
    risk_free_rate: float = 0.0
    name: str = ""
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the request.

        Raises:
            EngineConfigurationError: If the balance, the annualisation
                convention or the seed is unusable.
            MarketDataError: If the data is missing or cannot be replayed.
        """
        if not self.data:
            message = "a backtest needs at least one instrument"
            raise MarketDataError(message)
        if self.initial_balance <= 0 or not np.isfinite(self.initial_balance):
            message = "initial balance must be a positive, finite number"
            raise EngineConfigurationError(
                message, context={"initial_balance": repr(self.initial_balance)}
            )
        if self.periods_per_year <= 0:
            message = "periods per year must be positive"
            raise EngineConfigurationError(
                message, context={"periods_per_year": self.periods_per_year}
            )
        validate_seed(self.seed)
        unknown = sorted(set(self.specs) - set(self.data))
        if unknown:
            message = "trading terms supplied for a symbol that is not in the data"
            raise EngineConfigurationError(
                message, context={"unknown": unknown, "symbols": sorted(self.data)}
            )

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the instruments in the run, sorted."""
        return tuple(sorted(self.data))

    @property
    def is_single_instrument(self) -> bool:
        """Return whether the run covers exactly one instrument."""
        return len(self.data) == 1

    def spec_for(self, symbol: str) -> TradingSpec:
        """Return an instrument's trading terms.

        Args:
            symbol: The instrument.

        Returns:
            The declared terms, or a generic unleveraged specification with a
            contract size of one. The result warns when a default was used: an
            unstated contract size makes a one-point move worth one currency
            unit, which is right for a cash equity and wrong by five orders of
            magnitude for spot FX.
        """
        declared = self.specs.get(symbol)
        if declared is not None:
            return declared
        return TradingSpec(
            instrument=_generic_instrument(symbol),
            minimum_size=0.0,
            size_step=0.0,
            leverage=1.0,
        )

    def defaulted_specs(self) -> tuple[str, ...]:
        """Return the symbols for which no trading terms were declared."""
        return tuple(symbol for symbol in self.symbols if symbol not in self.specs)

    def configuration(self) -> dict[str, Any]:
        """Return every policy in force, for the run manifest.

        Returns:
            A JSON-serialisable mapping. Everything here changes results, so
            everything here is part of the run's identity.
        """
        return {
            "initial_balance": self.initial_balance,
            "currency": self.currency,
            "fill_timing": str(self.fill_timing),
            "intrabar": str(self.intrabar),
            "end_of_data": str(self.end_of_data),
            "indicator_mode": str(self.indicator_mode),
            "indicators": [_describe_entry(entry) for entry in self.indicators],
            "features": [_describe_entry(entry) for entry in self.features],
            "periods_per_year": self.periods_per_year,
            "risk_free_rate": self.risk_free_rate,
            "observers": [describe_observer(observer) for observer in self.observers],
        }

    def with_(self, **changes: Any) -> BacktestRequest:
        """Return a copy with fields replaced.

        Args:
            **changes: Fields to change.

        Returns:
            A new request. This is how a caller submits a second configuration:
            explicitly, as a separate request that produces a separately
            identifiable backtest. The engine never varies anything itself.

        Example:
            >>> from aqrp.domain.chunks import BarChunk
            >>> class Flat:
            ...     strategy_id = "flat"
            ...     version = "1.0.0"
            ...
            ...     def on_bar(self, context): ...
            >>> chunk = BarChunk.from_arrays(
            ...     ["2026-01-01", "2026-01-02"],
            ...     [1.0, 2.0],
            ...     [1.0, 2.0],
            ...     [1.0, 2.0],
            ...     [1.0, 2.0],
            ...     [1.0, 1.0],
            ... )
            >>> base = BacktestRequest(data={"X": chunk}, strategy=Flat())
            >>> base.with_(initial_balance=50_000.0).initial_balance
            50000.0
        """
        return replace(self, **changes)

    def align(self) -> AlignedDataset:
        """Project the request's instruments onto one replay timeline.

        Returns:
            The aligned dataset.

        Raises:
            MarketDataError: If a series cannot be replayed.
        """
        return align_dataset(self.data)


def _generic_instrument(symbol: str) -> Any:
    """Build a placeholder instrument for a symbol with no declared terms.

    Args:
        symbol: The instrument's symbol.

    Returns:
        An instrument with a contract size of one and a hundredth-unit tick.
    """
    from aqrp.domain.enums import AssetClass  # noqa: PLC0415 - local to the fallback
    from aqrp.domain.instrument import Instrument  # noqa: PLC0415 - local to the fallback

    return Instrument(
        symbol=symbol,
        asset_class=AssetClass.EQUITY,
        tick_size=_DEFAULT_TICK,
        contract_size=1.0,
        description="generic specification supplied by the engine",
    )


def _describe_entry(entry: Any) -> Any:
    """Render an indicator or feature shorthand for the manifest.

    Args:
        entry: A name, or a ``(name, parameters)`` pair, or a longer tuple.

    Returns:
        A JSON-serialisable description.
    """
    if isinstance(entry, str):
        return entry
    if isinstance(entry, list | tuple):
        return [_describe_entry(item) for item in entry]
    if isinstance(entry, dict):
        return dict(sorted(entry.items()))
    return str(entry)


#: Tick size for an instrument the caller did not specify. Small enough not to
#: quantise a real price away, and only ever reached when the result is already
#: warning that the specification was defaulted.
_DEFAULT_TICK = 0.01
