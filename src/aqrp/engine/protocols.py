"""The contracts Module 013 consumes, declared by the module that consumes them.

The engine calls a strategy and hands its orders to an execution model. Neither
exists yet: the strategy framework is Module 016 and the execution and cost
models are Module 014, both numbered above the engine and both forbidden
imports. So the engine declares the abstraction, and they satisfy it.

That placement is a decision with alternatives, recorded in
``docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md``. The short
version: `aqrp.ports` is the *infrastructure* inversion point and may not name a
layer-6 type, so a `Strategy` protocol whose method receives a
:class:`~aqrp.engine.context.StrategyContext` cannot live there without dragging
a mutable, single-bar-lifetime object down into the immutable domain layer.

Everything here is a :class:`~typing.Protocol`. An implementation inherits
nothing and imports nothing at runtime: a dataclass, a closure-carrying object
and a twelve-line test double are all strategies if they have the members.
:func:`validate_strategy` checks that once, before the run, and names every
missing member - rather than failing on bar one with an ``AttributeError`` that
names the first.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.engine.errors import StrategyContractError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from aqrp.domain.positions import Trade
    from aqrp.engine.accounting import AccountState
    from aqrp.engine.context import StrategyContext
    from aqrp.engine.enums import RejectionReason
    from aqrp.engine.orders import Fill, WorkingOrder
    from aqrp.engine.specs import (
        ExecutionContext,
        MatchResult,
        RiskContext,
        SizingContext,
        TradingSpec,
    )

__all__ = [
    "CommissionModel",
    "ExecutionModel",
    "PortfolioObserver",
    "PositionSizer",
    "RiskControl",
    "SlippageModel",
    "SpreadModel",
    "Strategy",
    "StrategyLifecycle",
    "describe_observer",
    "describe_strategy",
    "validate_strategy",
]

#: Members every strategy must have, checked before a run starts.
REQUIRED_STRATEGY_MEMBERS: tuple[str, ...] = ("strategy_id", "version", "on_bar")

#: Hooks a strategy may have. Absent ones are simply not called; the engine
#: records which were found, so a run's manifest says what was wired.
OPTIONAL_STRATEGY_HOOKS: tuple[str, ...] = ("on_start", "on_fill", "on_trade", "on_finish")


@runtime_checkable
class Strategy(Protocol):
    """A rule the engine executes, exactly as given.

    The engine calls :meth:`on_bar` once per replay instant, after the bar has
    completed, with a context whose market data is bounded by the replay cursor.
    A strategy issues orders by calling the context; it is handed no way to
    reach the engine's state, the future, or the run's result.

    ``strategy_id`` and ``version`` are not decoration: they go into the run
    manifest, and a result whose record cannot name the version of the rule that
    produced it is not reproducible. They are the reason this is a protocol
    rather than a bare callable.
    """

    @property
    def strategy_id(self) -> str:
        """Return a stable identifier for this rule."""
        ...

    @property
    def version(self) -> str:
        """Return the rule's version, recorded in the run manifest."""
        ...

    def on_bar(self, context: StrategyContext) -> None:
        """React to the bar the replay has just reached.

        Args:
            context: What is knowable now, and the surface for issuing orders.
                Reading beyond the current bar raises
                :class:`~aqrp.engine.errors.LookaheadError`.
        """
        ...


@runtime_checkable
class StrategyLifecycle(Protocol):
    """Hooks a strategy may implement in addition to :meth:`Strategy.on_bar`.

    Separate from :class:`Strategy` so that the required surface stays three
    members. A strategy implements any subset; the engine calls what is there.
    """

    def on_start(self, context: StrategyContext) -> None:
        """Prepare, before the first bar.

        Args:
            context: The context, positioned before the replay starts. Market
                data is not readable yet, by construction.
        """
        ...

    def on_fill(self, context: StrategyContext, fill: Fill) -> None:
        """React to one executed leg.

        Args:
            context: What is knowable now.
            fill: The leg that executed, with its costs broken out.
        """
        ...

    def on_trade(self, context: StrategyContext, trade: Trade) -> None:
        """React to a completed round trip.

        Args:
            context: What is knowable now.
            trade: The closed trade, with its exit reason.
        """
        ...

    def on_finish(self, context: StrategyContext) -> None:
        """Clean up, after the last bar and before positions are settled.

        Args:
            context: The context at the final bar. Orders issued here are not
                executed - there is no bar left to execute them on - and the
                engine says so in the result's warnings rather than dropping
                them silently.
        """
        ...


@runtime_checkable
class ExecutionModel(Protocol):
    """Decides whether a working order trades against a bar, and at what price.

    Deliberately narrow. The model answers *are this order's own terms met by
    this bar, and for how much* - it does not apply spread, slippage or
    commission. Those come from the cost model and are applied by the engine,
    which is what allows a recorded order stream to be re-costed under different
    assumptions without re-running the loop, and what stops two execution models
    from disagreeing about what a commission is.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the run manifest."""
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and parameters.

        Returns:
            A JSON-serialisable mapping. Two runs whose execution fingerprints
            differ are not comparable.
        """
        ...

    def match(self, order: WorkingOrder, context: ExecutionContext) -> MatchResult:
        """Match one order against one bar.

        Args:
            order: The working order.
            context: The bar, the instrument's terms and the policies in force.
                A closed set: a model that could reach the whole replay could
                match against a later bar.

        Returns:
            What traded, at what reference price, or why the order was refused.
            A result with no fill and no rejection means the order is still
            working.
        """
        ...


@runtime_checkable
class SpreadModel(Protocol):
    """Returns how far the tradeable price sits from the reference price."""

    def half_spread(self, *, price: float, bar: Any = None) -> float:
        """Return half the bid-ask spread, in price units.

        Args:
            price: The reference price.
            bar: The bar being traded, for a model that varies with it.

        Returns:
            A non-negative magnitude. The engine applies it against the
            direction of the trade; a model never returns a favourable number.
        """
        ...


@runtime_checkable
class SlippageModel(Protocol):
    """Returns how much worse than the tradeable price a fill is."""

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: Any = None,
        spec: Any = None,
        side: Any = None,
        sequence: int = 0,
    ) -> float:
        """Return the adverse price move for one fill.

        Args:
            price: The reference price.
            quantity: Size traded.
            bar: The bar being traded.
            spec: The instrument's trading terms.
            side: The direction.
            sequence: The fill's sequence number in the run. A stochastic model
                must derive its draw from this and a recorded seed, never from
                the global random state.

        Returns:
            A non-negative magnitude, in price units.
        """
        ...


@runtime_checkable
class CommissionModel(Protocol):
    """Returns what the venue charges for a fill.

    ``symbol`` and ``side`` are **optional context**: an implementation that does
    not need them omits them from its signature entirely, and
    :meth:`~aqrp.engine.costs.CostModel.charge` inspects the model once, at
    construction, and forwards only what it accepts. Every reference model here
    omits them; Module 014's symbol-specific schedules and its side-dependent
    regulatory fees need them, and could not be expressed without them
    (`ADR-0019 <../../../docs/adr/0019-module-014-extends-two-module-013-seams.md>`_).
    """

    def commission(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Any = None,
    ) -> float:
        """Return the charge for one fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units of the underlying per contract.
            symbol: The instrument, for a schedule that varies by it. Optional -
                a model that does not declare this parameter is never passed it.
            side: The direction, for a charge levied on one side only. Optional
                on the same terms.

        Returns:
            A non-negative charge in quote currency.
        """
        ...


@runtime_checkable
class PositionSizer(Protocol):
    """Turns a decision to trade into a quantity.

    Sizing is separate from the strategy on purpose. A rule that emitted sizes
    directly could bypass the risk controls, and two rules sized differently are
    not comparable even when their signals are identical.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the run manifest."""
        ...

    def size(self, context: SizingContext) -> float:
        """Return the quantity to trade.

        Args:
            context: The price, the account and the instrument's terms.

        Returns:
            An unsigned quantity. ``0.0`` declines the trade, which the engine
            records as a rejection rather than discarding.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the sizer's identity and parameters."""
        ...


@runtime_checkable
class RiskControl(Protocol):
    """Refuses an order that would breach a limit.

    Applied after sizing and before submission, so nothing a strategy can do
    routes around it.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the run manifest."""
        ...

    def check(self, context: RiskContext) -> RejectionReason | None:
        """Decide whether an order may proceed.

        Args:
            context: The order, the account and the book.

        Returns:
            ``None`` to allow it, or the reason to refuse it. Refusals are
            recorded in the order ledger: a strategy generating rejected orders
            is a finding, and an engine that dropped them would hide it.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the control's identity and parameters."""
        ...


@runtime_checkable
class PortfolioObserver(Protocol):
    """Watches the run's fills and marks without being able to change them.

    Declared here for the reason
    `ADR-0018 <../../../docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md>`_
    gives and extended for the reason
    `ADR-0021 <../../../docs/adr/0021-the-engine-notifies-a-portfolio-observer.md>`_
    gives: a portfolio-level risk control needs the *book*, and
    :class:`~aqrp.engine.specs.RiskContext` carries account aggregates only. It
    has no per-instrument breakdown, no clock, and no way to learn that a fill
    happened - so a limit on concentration, on a group's exposure or on the
    day's loss could not be enforced inside a run at all.

    **An observer is told; it is never asked.** The engine ignores every return
    value and calls no method that could refuse, resize or reorder anything. A
    run with observers attached produces the same fills as the same run without
    them, which is asserted by test rather than intended - the observers appear
    in the manifest precisely because a *pair* of an observer and a risk control
    that reads it does change a run, and a result whose record could not name
    that pair would not be reproducible.

    Both methods are optional in practice: the engine calls what is there, so an
    object implementing only :meth:`on_fill` is a valid observer.
    """

    def on_fill(self, fill: Fill, spec: TradingSpec) -> None:
        """React to one executed leg, after the engine has settled it.

        Args:
            fill: The leg, with its costs broken out.
            spec: The instrument's trading terms.
        """
        ...

    def on_mark(self, state: AccountState, prices: Mapping[str, float]) -> None:
        """React to the account being marked at a bar's close.

        Args:
            state: The account snapshot, with its identities already asserted.
            prices: The marking price per instrument at this instant.
        """
        ...


#: Hooks an observer may implement. Absent ones are simply not called, and the
#: run's manifest records which were found - a run in which ``on_mark`` existed
#: and a run in which it did not are different runs.
OBSERVER_HOOKS: tuple[str, ...] = ("on_fill", "on_mark")


def describe_observer(observer: object) -> dict[str, Any]:
    """Return what the run manifest records about a portfolio observer.

    Args:
        observer: The observer.

    Returns:
        Its fingerprint when it publishes one, otherwise its class - so a
        third-party observer still leaves a trace - together with the hooks it
        implements.

    Example:
        >>> class Watcher:
        ...     def on_fill(self, fill, spec): ...
        >>> describe_observer(Watcher())["hooks"]
        ['on_fill']
    """
    described: dict[str, Any] = {
        "class": type(observer).__name__,
        "module": type(observer).__module__,
        "hooks": [hook for hook in OBSERVER_HOOKS if callable(getattr(observer, hook, None))],
    }
    fingerprint = getattr(observer, "fingerprint", None)
    if callable(fingerprint):
        result = fingerprint()
        if isinstance(result, dict):
            described["fingerprint"] = dict(result)
    return described


def validate_strategy(candidate: object) -> None:
    """Check an object against the strategy protocol before a run starts.

    Args:
        candidate: The object submitted as a strategy.

    Raises:
        StrategyContractError: If any required member is missing, listing all of
            them. Checked once, here, so a run that cannot work fails in the
            first millisecond rather than on the first bar - and so the message
            names the contract rather than an attribute.

    Example:
        >>> class Rule:
        ...     strategy_id = "demo"
        ...     version = "1.0.0"
        ...
        ...     def on_bar(self, context): ...
        >>> validate_strategy(Rule())
        >>> validate_strategy(object())
        Traceback (most recent call last):
            ...
        aqrp.engine.errors.StrategyContractError: object does not satisfy the strategy protocol ...
    """
    missing = [member for member in REQUIRED_STRATEGY_MEMBERS if not hasattr(candidate, member)]
    if missing:
        message = "object does not satisfy the strategy protocol"
        raise StrategyContractError(
            message,
            context={
                "type": type(candidate).__name__,
                "missing": missing,
                "required": list(REQUIRED_STRATEGY_MEMBERS),
            },
        )
    if not callable(candidate.on_bar):  # type: ignore[attr-defined]
        message = "strategy on_bar is not callable"
        raise StrategyContractError(message, context={"type": type(candidate).__name__})


def describe_strategy(strategy: object) -> dict[str, Any]:
    """Return what the run manifest records about a strategy.

    Args:
        strategy: The strategy, already validated.

    Returns:
        Its identity, version, class and the optional hooks it implements. The
        hook list is part of the record because a run in which ``on_fill``
        existed and a run in which it did not are different runs.

    Example:
        >>> class Rule:
        ...     strategy_id = "demo"
        ...     version = "1.0.0"
        ...
        ...     def on_bar(self, context): ...
        ...     def on_finish(self, context): ...
        >>> describe_strategy(Rule())["hooks"]
        ['on_finish']
    """
    return {
        "strategy_id": str(getattr(strategy, "strategy_id", "")),
        "version": str(getattr(strategy, "version", "")),
        "class": type(strategy).__name__,
        "module": type(strategy).__module__,
        "hooks": [
            hook for hook in OPTIONAL_STRATEGY_HOOKS if callable(getattr(strategy, hook, None))
        ],
    }
