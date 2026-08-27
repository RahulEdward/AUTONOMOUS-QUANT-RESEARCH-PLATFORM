"""Backtesting, costs, portfolio state and strategies: the evaluation layer's face.

Four services fronting Modules 013, 014, 015 and 016 — the four the platform
guards most carefully, and for the same reason in each case: they sit *beneath*
every research module, so a search that reached into them could choose its own
evaluation and leave no trace.

**The SDK inherits all four boundaries and adds none of its own.**

* :class:`BacktestService` runs exactly the one request it is handed. N
  strategies are N calls, made by a caller that records what it tried — the
  sentence is Module 013's and this service does not soften it.
* :class:`ExecutionService` re-costs a recorded order stream under a declared
  cost model. It does not choose the model, because a cost assumption selected
  to flatter a result is the one form of overfitting that leaves no trace in the
  equity curve.
* :class:`PortfolioService` evaluates an order against the limits already
  configured. It does not size, does not widen a limit, and does not decide what
  to trade.
* :class:`StrategyService` lists, describes and instantiates strategies that
  were **declared**. It does not generate one, does not mutate parameters, and
  has no method that returns a "best" anything.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.engine import ENGINE_VERSION, BacktestEngine
from aqrp.execution.recosting import order_stream_from_result, recost
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.services.base import Service
from aqrp.strategies import StrategyRegistry

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.engine import BacktestRequest, BacktestResult, TradingSpec
    from aqrp.execution import OrderStream, RecostReport, TransactionCostModel
    from aqrp.portfolio import (
        Commitments,
        PortfolioEngine,
        PortfolioSnapshot,
        ProposedOrder,
        RiskDecision,
    )
    from aqrp.sdk.results import Response
    from aqrp.strategies import Strategy

__all__ = [
    "BacktestService",
    "ExecutionService",
    "PortfolioService",
    "StrategyService",
]


class BacktestService(Service):
    """Run one backtest. Module 013's public face.

    Delegates to :class:`aqrp.engine.BacktestEngine`. The engine evaluates
    exactly the one strategy and the one configuration it is given and returns a
    deterministic, auditable result. This service adds a request identity and a
    provenance envelope; it adds no behaviour.

    **There is no ``run_many``.** A method that took a list of requests would be
    a search surface: it would make "try these forty and see" a single call with
    a single record, which is exactly the shape Module 013's boundary exists to
    prevent. N backtests are N calls, and the caller records what they tried.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> service = BacktestService(capabilities=CapabilitySet.discover())
        >>> service.operations()
        ['run']
    """

    NAME: ClassVar[str] = "backtest"
    CAPABILITY: ClassVar[Capability] = Capability.BACKTEST
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.engine",)

    def run(self, request: BacktestRequest) -> Response[BacktestResult]:
        """Run exactly the backtest the request describes.

        Args:
            request: Module 013's own request object, passed through unchanged.
                The SDK does not adjust a parameter, substitute a cost model or
                widen a date range — rule 10.

        Returns:
            The result, carrying the engine's own run identity and manifest.

        Raises:
            SDKCapabilityError: If backtesting is not available here.
            SDKValidationError: If the request violates the engine's contract.
            SDKExecutionError: If the run fails.
        """
        return self._delegate(
            "run",
            lambda: BacktestEngine(request).run(),
            arguments={"request": _label(request)},
            source_version=ENGINE_VERSION,
        )


class ExecutionService(Service):
    """Re-cost a recorded order stream. Module 014's public face.

    Delegates to :mod:`aqrp.execution.recosting`. Re-costing is the operation
    Module 014 exists to make possible: take the orders a run actually produced
    and price them again under a different declared cost model, without
    re-running the engine.

    **The cost model is the caller's.** This service never selects one, never
    defaults one and never tunes one. A cost assumption chosen to suit a result
    changes the equity curve without changing a single price, and the choice has
    to belong to somebody who can be asked why they made it.
    """

    NAME: ClassVar[str] = "execution"
    CAPABILITY: ClassVar[Capability] = Capability.EXECUTION
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.execution",)

    def recost(self, stream: OrderStream, costs: TransactionCostModel) -> Response[RecostReport]:
        """Re-price a recorded order stream under a declared cost model.

        Args:
            stream: The recorded orders and the bars they met.
            costs: The cost model to apply. **The caller's choice.**

        Returns:
            The report, carrying Module 014's own digest.

        Raises:
            SDKCapabilityError: If execution modelling is not available here.
            SDKExecutionError: If re-costing fails.
        """
        return self._delegate(
            "recost",
            lambda: recost(stream, costs),
            arguments={"stream": _label(stream), "costs": _label(costs)},
        )

    def order_stream(
        self,
        result: BacktestResult,
        *,
        specs: Mapping[str, TradingSpec],
        data: Mapping[str, Any] | None = None,
    ) -> Response[OrderStream]:
        """Extract the recorded order stream from a backtest result.

        Args:
            result: A completed backtest result.
            specs: The trading terms per symbol - **the same ones the run used**.
                Required by Module 014 because the result does not carry them in
                an executable form, and required here for the same reason: the
                SDK will not substitute a plausible default, since a re-cost
                against terms the run did not use is a re-cost of a different
                run.
            data: The bars the run replayed, for a cost model that reads volume
                or range. Optional; a model that reads neither does not need
                them.

        Returns:
            The order stream, ready to hand to :meth:`recost`. The costs the run
            actually charged are deliberately not carried over - that is Module
            014's decision and this service does not undo it.

        Raises:
            SDKCapabilityError: If execution modelling is not available here.
            SDKExecutionError: If the result carries no usable stream.
        """
        return self._delegate(
            "order_stream",
            lambda: order_stream_from_result(result, specs=specs, data=data),
            arguments={"result": _label(result), "symbols": sorted(specs)},
        )


class PortfolioService(Service):
    """Ask the portfolio whether an order may proceed. Module 015's public face.

    Delegates to a caller-supplied :class:`aqrp.portfolio.PortfolioEngine`. The
    engine is supplied rather than constructed here because it owns state — a
    position ledger, an audit trail — and an SDK that built one per call would be
    answering every question against an empty book.

    **It answers one question about an order it is handed**: may this proceed,
    given what is held and what was configured. It never sizes, never widens a
    limit and never decides what to trade. A risk layer that could relax its own
    limits leaves no trace at all: the run simply looks like one that was never
    near them.
    """

    NAME: ClassVar[str] = "portfolio"
    CAPABILITY: ClassVar[Capability] = Capability.PORTFOLIO
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.portfolio",)

    def evaluate(
        self,
        engine: PortfolioEngine,
        order: ProposedOrder,
        *,
        commitments: Commitments | None = None,
    ) -> Response[RiskDecision]:
        """Evaluate a proposed order against the configured limits.

        Args:
            engine: The caller's portfolio engine, holding the live book.
            order: The order to evaluate. **The caller's** — this service does
                not construct, size or adjust one.
            commitments: Outstanding commitments to account for.

        Returns:
            The decision, with Module 015's own audit trail attached to it. A
            refusal is a successful call: the platform ran and said no.

        Raises:
            SDKCapabilityError: If the portfolio layer is not available here.
            SDKExecutionError: If evaluation fails.
        """
        return self._delegate(
            "evaluate",
            lambda: engine.evaluate(order, commitments=commitments),
            arguments={"order": _label(order)},
        )

    def snapshot(self, engine: PortfolioEngine) -> Response[PortfolioSnapshot]:
        """Return the portfolio's current state.

        Args:
            engine: The caller's portfolio engine.

        Returns:
            The snapshot, carrying Module 015's own fingerprint. A reading at a
            moment, not a live view.

        Raises:
            SDKCapabilityError: If the portfolio layer is not available here.
            SDKExecutionError: If the snapshot cannot be taken.
        """
        return self._delegate("snapshot", engine.snapshot, arguments={})


class StrategyService(Service):
    """List, describe and instantiate declared strategies. Module 016's face.

    Delegates to :class:`aqrp.strategies.StrategyRegistry`. A strategy is
    **declared, not discovered**: this service can tell you what is registered
    and build one from parameters you supply, and it has no method that
    generates, mutates, ranks or selects one. Those are Modules 020-027, above
    this layer, and an SDK method that did them would be a search with no record.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> sorted(StrategyService(capabilities=CapabilitySet.discover()).operations())
        ['create', 'describe_registry', 'list_strategies']
    """

    NAME: ClassVar[str] = "strategies"
    CAPABILITY: ClassVar[Capability] = Capability.STRATEGIES
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.strategies",)

    def __init__(self, *, registry: StrategyRegistry | None = None, **kwargs: Any) -> None:
        """Construct the service over a registry.

        Args:
            registry: The registry to front. A fresh
                :class:`~aqrp.strategies.StrategyRegistry` when omitted, so a
                caller who registers their own strategies passes theirs and the
                SDK never holds a shared mutable one.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._registry = registry if registry is not None else StrategyRegistry()

    @property
    def registry(self) -> StrategyRegistry:
        """Return the registry this service fronts.

        Returns:
            The caller's registry, or the one built at construction. Exposed so
            a caller can register their own strategies — the SDK provides no
            registration wrapper, because Module 016's own API is the contract
            for that and wrapping it would create a second one.
        """
        return self._registry

    def list_strategies(self) -> Response[tuple[str, ...]]:
        """Return the registered strategy identifiers.

        Returns:
            The identifiers in Module 016's own order. Not sorted by any measure
            of performance, because there is no such measure here and a
            "recommended" order is a ranking.

        Raises:
            SDKCapabilityError: If strategies are not available here.
        """
        return self._delegate("list_strategies", self._registry.list, arguments={})

    def describe_registry(self) -> Response[dict[str, Any]]:
        """Return the registry's own description of what it holds.

        Named ``describe_registry`` rather than ``describe`` because
        :meth:`~aqrp.sdk.services.base.Service.describe` already means "what is
        this service and what does it front", and two methods of the same name
        answering two questions is how an integrator reads the wrong one.

        Returns:
            Module 016's description mapping, unmodified.

        Raises:
            SDKCapabilityError: If strategies are not available here.
        """
        return self._delegate("describe_registry", self._registry.describe, arguments={})

    def create(
        self, strategy_id: str, *, universe: Sequence[str], **parameters: Any
    ) -> Response[Strategy]:
        """Instantiate a declared strategy with caller-supplied parameters.

        Args:
            strategy_id: Which registered strategy to build.
            universe: The instruments it will trade. The caller's.
            **parameters: The strategy's parameters. **Passed through exactly** —
                "period = 20" means exactly twenty, and this service does not
                vary, sweep or default one.

        Returns:
            The strategy instance, carrying Module 016's own strategy identity.

        Raises:
            SDKCapabilityError: If strategies are not available here.
            SDKNotFoundError: If no such strategy is registered.
            SDKValidationError: If the parameters violate the declared schema.
        """
        return self._delegate(
            "create",
            lambda: self._registry.create(strategy_id, universe=universe, **parameters),
            arguments={
                "strategy_id": strategy_id,
                "universe": list(universe),
                "parameters": {key: _scalar(value) for key, value in sorted(parameters.items())},
            },
        )


def _label(value: object) -> str:
    """Return a stable short label for an object, for a request identity.

    Args:
        value: The object.

    Returns:
        Its own identity where it publishes one, and its type name otherwise.
        Never a digest of the whole object: the artefact's identity belongs to
        the module that produced it.
    """
    for attribute in ("identity", "fingerprint", "digest", "run_id", "request_id"):
        found = getattr(value, attribute, None)
        if found:
            return str(found)
    return type(value).__name__


def _scalar(value: object) -> Any:
    """Return a JSON-representable form of a parameter value.

    Args:
        value: The parameter.

    Returns:
        The value unchanged when it is a JSON scalar, and its text otherwise.
        A request identity must be derivable from any parameter a strategy
        accepts, and refusing to fingerprint a call because a parameter is an
        enum would make the identity unavailable exactly when it is wanted.
    """
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
