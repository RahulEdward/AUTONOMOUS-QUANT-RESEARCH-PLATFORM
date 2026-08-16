"""Wiring one strategy into one backtest, with nothing left implicit.

Two functions. :func:`build_request` assembles the
:class:`~aqrp.engine.request.BacktestRequest` a strategy implies - its declared
indicators and features become the run's columns, its identity goes into the
run's metadata, and the runner becomes the object Module 013 drives.
:func:`run_strategy` calls it and executes the result.

**One strategy, one configuration, one result.** That is Module 013's rule
(`ADR-0017 <../../../docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md>`_)
and this module inherits it unchanged. Neither function takes a list of
strategies, a list of parameterisations, a range or a grid; neither returns more
than one result; and neither compares, ranks or selects anything. N strategies
are N calls made by a caller who records what they tried, and building the
machinery that makes those N calls for them is a later module's subject, not
this one's.

**The columns come from the declaration.** A run built here computes exactly the
indicators and features the strategy declared - no more, which would cost time
on every bar, and no fewer, which would fail on the first decision. That is the
practical payoff of making dependencies declarative rather than discovering them
from what a rule happened to read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.engine.engine import run_backtest
from aqrp.engine.request import BacktestRequest
from aqrp.strategies.journal import DEFAULT_JOURNAL_CAPACITY
from aqrp.strategies.runner import StrategyRunner

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.domain.chunks import BarChunk
    from aqrp.engine.result import BacktestResult
    from aqrp.engine.specs import TradingSpec
    from aqrp.strategies.journal import StrategyJournal
    from aqrp.strategies.protocol import Strategy

__all__ = ["StrategyRun", "build_request", "run_strategy"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyRun:
    """One strategy's backtest and the strategy's own side of it.

    Attributes:
        result: Module 013's result - the equity curve, the ledgers, the
            metrics and the manifest.
        runner: The runner that drove the rule, holding its journal and its
            final state.

    The two halves answer different questions and neither substitutes for the
    other. The result says what happened to the orders that reached the book;
    the journal says what the rule *wanted*, including the requests that were
    declined before submission and never reached the book at all.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.strategies.catalogue import BuyAndHold
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02", "2026-01-03"],
        ...     [100.0, 101.0, 102.0],
        ...     [100.5, 101.5, 103.0],
        ...     [99.5, 100.5, 101.5],
        ...     [100.0, 101.0, 102.5],
        ...     [1.0, 1.0, 1.0],
        ... )
        >>> run = run_strategy(BuyAndHold(universe=("X",)), data={"X": chunk})
        >>> run.result.bars_processed
        3
        >>> run.journal.counts()["signals"]
        3
    """

    result: BacktestResult
    runner: StrategyRunner

    @property
    def journal(self) -> StrategyJournal:
        """Return the strategy's audit trail for this run."""
        return self.runner.journal

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary of both halves.

        Returns:
            The run's identity and headline figures, plus the journal's counts.
            Not the records themselves: a summary holding a million intents is
            not a summary.
        """
        return {
            "strategy": self.runner.spec.identity.describe(),
            "run": self.result.manifest.fingerprint(),
            "bars_processed": self.result.bars_processed,
            "journal": self.journal.describe(),
        }


def build_request(
    strategy: Strategy,
    *,
    data: Mapping[str, BarChunk],
    specs: Mapping[str, TradingSpec] | None = None,
    journal_capacity: int = DEFAULT_JOURNAL_CAPACITY,
    exchange: str | None = None,
    **changes: Any,
) -> tuple[BacktestRequest, StrategyRunner]:
    """Assemble the backtest one strategy implies.

    Args:
        strategy: The rule.
        data: Bars keyed by symbol. Must carry every instrument the strategy
            declared; it may carry more, which the strategy simply cannot see.
        specs: Trading terms per instrument, used both by Module 013 and when
            resolving the rule's sizing instructions.
        journal_capacity: How many records of each kind the runner keeps.
        exchange: The venue code, for a strategy declaring an exchange-traded
            session calendar.
        **changes: Anything else on
            :class:`~aqrp.engine.request.BacktestRequest` - the cost model, the
            sizer, the risk controls, the portfolio observers, the fill timing,
            the seed. Everything that can change a number stays on the request,
            where a result's record can name it.

    Returns:
        The request and the runner it drives. The runner is returned because the
        journal is on it, and a caller that only kept the result would lose
        every record of what the rule asked for and was refused.

    Raises:
        StrategyDefinitionError: If the object does not satisfy the strategy
            protocol, or its declared session calendar cannot be built.
        MarketDataError: If the series cannot be replayed.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.strategies.catalogue import BuyAndHold
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [100.0, 101.0],
        ...     [100.0, 101.0],
        ...     [100.0, 101.0],
        ...     [100.0, 101.0],
        ...     [1.0, 1.0],
        ... )
        >>> request, runner = build_request(BuyAndHold(universe=("X",)), data={"X": chunk})
        >>> request.strategy is runner
        True
        >>> request.metadata["strategy_id"]
        'buy_and_hold'
    """
    runner = StrategyRunner(
        strategy, specs=specs, journal_capacity=journal_capacity, exchange=exchange
    )
    spec = runner.spec
    # Checked here rather than only inside the run: the engine wraps whatever a
    # strategy hook raises in a StrategyExecutionError naming a bar, and "the
    # data does not carry an instrument this rule declared" is not a failure at
    # a bar. It is a request that could never have run.
    spec.validate_data(tuple(data))
    metadata: dict[str, str] = {
        "strategy_id": spec.strategy_id,
        "strategy_version": spec.version,
        "strategy_identity": spec.identity.fingerprint(),
        "strategy_parameters": str(spec.parameters),
        "strategy_warmup": str(spec.warmup),
        **dict(changes.pop("metadata", {})),
    }
    request = BacktestRequest(
        data=data,
        strategy=runner,
        specs=dict(specs or {}),
        indicators=spec.indicator_entries(),
        features=spec.feature_entries(),
        name=changes.pop("name", "") or spec.identity.label,
        metadata=metadata,
        **changes,
    )
    return request, runner


def run_strategy(
    strategy: Strategy,
    *,
    data: Mapping[str, BarChunk],
    specs: Mapping[str, TradingSpec] | None = None,
    journal_capacity: int = DEFAULT_JOURNAL_CAPACITY,
    exchange: str | None = None,
    **changes: Any,
) -> StrategyRun:
    """Execute one strategy over one dataset under one configuration.

    Args:
        strategy: The rule.
        data: Bars keyed by symbol.
        specs: Trading terms per instrument.
        journal_capacity: How many records of each kind the runner keeps.
        exchange: The venue code, for an exchange-traded session calendar.
        **changes: Anything else on
            :class:`~aqrp.engine.request.BacktestRequest`.

    Returns:
        The result and the runner that produced it.

    Raises:
        StrategyDefinitionError: If the strategy or its declaration is invalid.
        StrategyExecutionError: If the rule raised while the engine was calling
            it, wrapped with the bar index and the timestamp.
        MarketDataError: If the series cannot be replayed.
    """
    request, runner = build_request(
        strategy,
        data=data,
        specs=specs,
        journal_capacity=journal_capacity,
        exchange=exchange,
        **changes,
    )
    return StrategyRun(result=run_backtest(request), runner=runner)
