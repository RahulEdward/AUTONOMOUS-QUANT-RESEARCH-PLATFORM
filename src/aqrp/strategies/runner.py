"""Driving a strategy through a Module 013 replay, and nothing else.

:class:`StrategyRunner` is the one object in this package that Module 013 sees.
It satisfies Module 013's own `Strategy` protocol - ``strategy_id``,
``version``, ``on_bar`` and the optional hooks - and translates between the two
worlds:

* it builds the :class:`~aqrp.strategies.context.DecisionContext` a rule reads,
  from the engine context the loop hands it;
* it advances the rule's state once per bar, and calls the rule only once every
  declared dependency is warm;
* it resolves each intent's sizing instruction through Module 015 and submits
  the result to Module 013 as a *proposal*;
* it journals every conclusion, every submitted request and every request that
  was declined before submission, with the reason.

**It never executes anything.** There is no broker here, no fill, no cost, no
position mutation. The runner calls
:meth:`~aqrp.engine.context.StrategyContext.submit` and stops. Everything after
that - the venue's minimum size, Module 013's risk controls, Module 015's
thirteen portfolio limits, Module 014's costs, the match against a bar - happens
in the modules that own it, and any of them may refuse.

**The rule never holds the engine context.** The runner receives it from the
loop and keeps it on the stack; the decision context stores it privately and
exposes no accessor. The single place in the platform where a strategy's request
becomes a Module 013 submission is :meth:`StrategyRunner._submit`, and it is
reachable from nothing a rule is handed.

**No intent is submitted before warm-up.** The gate is on submission rather than
only on ``on_bar``, so an intent emitted from any hook - a fill, a session
boundary - is subject to it too. A rule that reached around the warm-up gate
would be trading on ``nan``.

**Ordering is fixed.** Per bar: advance the state, observe the session, call the
rule if warm, drain and submit. Per fill: ``on_fill``, then
``on_position_update``, then drain and submit. Two runs of the same request
therefore emit the same intents in the same order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.engine.specs import TradingSpec
from aqrp.strategies.context import DecisionContext
from aqrp.strategies.events import PositionUpdate
from aqrp.strategies.journal import DEFAULT_JOURNAL_CAPACITY, StrategyJournal
from aqrp.strategies.protocol import describe_strategy, validate_strategy
from aqrp.strategies.session import SessionTracker
from aqrp.strategies.sizing import resolve_sizing
from aqrp.strategies.state import StateSnapshot, StrategyState

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.domain.positions import Position
    from aqrp.engine.context import StrategyContext
    from aqrp.engine.orders import Fill
    from aqrp.strategies.intents import OrderIntent
    from aqrp.strategies.protocol import Strategy
    from aqrp.strategies.spec import StrategySpec

__all__ = ["DECLINED_AFTER_LAST_BAR", "RunnerSnapshot", "StrategyRunner"]

#: Recorded against an intent emitted from ``finalize``, where no bar remains to
#: execute it against.
DECLINED_AFTER_LAST_BAR = "emitted after the final bar; no bar remains to execute against"


@dataclass(frozen=True, slots=True, kw_only=True)
class RunnerSnapshot:
    """Everything needed to resume a strategy where it left off.

    Attributes:
        state: The rule's own state, verifiable and identity-stamped.
        index: The replay index the snapshot was taken at.
        session_label: The Module 008 session label observed at that bar.
        session_active: The sessions active at that bar.

    The session fields are here for one reason: a tracker restored empty would
    report a boundary on the first bar after the resume that a continuous run
    never saw, and a session-aware rule would then take a decision the
    continuous run did not.

    Example:
        >>> from aqrp.strategies.state import StrategyState
        >>> state = StrategyState()
        >>> state.observe()
        >>> snapshot = RunnerSnapshot(
        ...     state=state.snapshot(
        ...         strategy_id="demo", strategy_version="1.0.0", identity="abc", index=4
        ...     ),
        ...     index=4,
        ... )
        >>> snapshot.describe()["index"]
        4
    """

    state: StateSnapshot
    index: int
    session_label: str = ""
    session_active: tuple[str, ...] = ()

    def describe(self) -> dict[str, Any]:
        """Return the snapshot as a JSON-ready mapping."""
        return {
            "state": self.state.describe(),
            "index": self.index,
            "session_label": self.session_label,
            "session_active": list(self.session_active),
        }


class StrategyRunner:
    """Adapts one Module 016 strategy to Module 013's replay loop.

    Attributes:
        strategy: The rule being driven.
        state: The rule's state - its own when it carries one, otherwise a
            state the runner holds on its behalf.
        journal: The rule's audit trail for this run.

    Example:
        >>> from aqrp.strategies.base import SignalStrategy
        >>> from aqrp.strategies.enums import Signal
        >>> class AlwaysLong(SignalStrategy):
        ...     STRATEGY_ID = "always_long"
        ...     VERSION = "1.0.0"
        ...
        ...     def decide(self, context, symbol):
        ...         return Signal.LONG
        >>> runner = StrategyRunner(AlwaysLong(universe=("X",)))
        >>> runner.strategy_id, runner.version
        ('always_long', '1.0.0')
        >>> runner.journal.counts()["intents"]
        0
    """

    __slots__ = ("_context", "_positions", "_sessions", "_specs", "journal", "state", "strategy")

    def __init__(
        self,
        strategy: Strategy,
        *,
        specs: Mapping[str, TradingSpec] | None = None,
        journal_capacity: int = DEFAULT_JOURNAL_CAPACITY,
        exchange: str | None = None,
    ) -> None:
        """Prepare to drive a strategy.

        Args:
            strategy: The rule. Validated against the protocol here, before any
                work, so an unrunnable one fails in the first millisecond.
            specs: Trading terms per instrument, used when resolving a sizing
                instruction. An instrument without one gets a generic
                specification - contract size one, no leverage - and the runner
                warns on the run's result, exactly as Module 013 does: an
                unstated contract size makes a one-point move worth one currency
                unit, which is right for a cash equity and wrong by five orders
                of magnitude for spot FX.
            journal_capacity: How many records of each kind to keep. Zero counts
                without storing, for a long sweep.
            exchange: The venue code, for a strategy whose declared session
                calendar is an exchange-traded asset class.

        Raises:
            StrategyDefinitionError: If the object does not satisfy the strategy
                protocol, or its declared session calendar cannot be built.
        """
        validate_strategy(strategy)
        carried = getattr(strategy, "state", None)
        self.strategy = strategy
        self.state: StrategyState = (
            carried if isinstance(carried, StrategyState) else StrategyState()
        )
        self.journal = StrategyJournal(journal_capacity)
        self._specs = dict(specs or {})
        self._context: DecisionContext | None = None
        self._positions: dict[str, Position | None] = {}
        self._sessions: SessionTracker | None = (
            SessionTracker.for_calendar(strategy.spec.session_calendar, exchange)
            if strategy.spec.session_calendar
            else None
        )

    # -- what Module 013 reads -------------------------------------------------

    @property
    def spec(self) -> StrategySpec:
        """Return the rule's declaration."""
        return self.strategy.spec

    @property
    def strategy_id(self) -> str:
        """Return the rule's identifier, recorded in the run manifest."""
        return self.spec.strategy_id

    @property
    def version(self) -> str:
        """Return the rule's code version, recorded in the run manifest."""
        return self.spec.version

    def fingerprint(self) -> dict[str, Any]:
        """Return what identifies this rule, for the run manifest.

        Returns:
            The strategy's whole declaration plus the hooks it implements. Two
            runs whose strategy fingerprints differ are not comparable.
        """
        return {
            "strategy": describe_strategy(self.strategy),
            "identity": self.spec.identity.describe(),
        }

    # -- Module 013's lifecycle ------------------------------------------------

    def on_start(self, context: StrategyContext) -> None:
        """Prepare the rule, before the first bar.

        Args:
            context: Module 013's context, positioned before the replay starts.
                Market data is not readable yet, by construction, so a rule's
                ``initialize`` seeds state rather than looking at prices.

        Raises:
            StrategyDefinitionError: If the run does not carry every instrument
                the strategy declared.
        """
        decision = self._ensure_context(context)
        self.spec.validate_data(context.symbols)
        undeclared = [symbol for symbol in self.spec.universe if symbol not in self._specs]
        if undeclared:
            context.warn(
                f"no trading terms were supplied to the strategy runner for {undeclared}; "
                "a generic specification was used when resolving sizing instructions - "
                "contract size 1, leverage 1"
            )
        initialize = getattr(self.strategy, "initialize", None)
        if callable(initialize):
            initialize(decision)
        self._drain(decision, context)

    def on_bar(self, context: StrategyContext) -> None:
        """Advance the rule by one bar.

        Args:
            context: Module 013's context at the bar just completed.

        The order is fixed: the state is advanced, the session is observed, the
        rule is called if every declared dependency is warm, and whatever it
        emitted is sized and submitted.
        """
        decision = self._ensure_context(context)
        self.state.observe()
        self.state.tick()
        self._observe_session(decision)
        if decision.is_warm:
            self.strategy.on_bar(decision)
        self._drain(decision, context)

    def on_fill(self, context: StrategyContext, fill: Fill) -> None:
        """Tell the rule that one leg executed.

        Args:
            context: Module 013's context. Position snapshots have been
                refreshed; the account snapshot is this bar's mark, taken before
                the fill.
            fill: The leg, with its costs broken out.

        A rule must never assume an intent was filled - this is how it finds out
        that one was, and ``on_position_update`` follows immediately with what
        the exposure was and what it now is. A fill in an instrument outside the
        declared universe is ignored: it belongs to something else in the run.
        """
        decision = self._ensure_context(context)
        if fill.symbol not in self.spec.universe:
            return
        previous = self._positions.get(fill.symbol)
        current = decision.position(fill.symbol)
        hook = getattr(self.strategy, "on_fill", None)
        if callable(hook):
            hook(decision, fill)
        update = getattr(self.strategy, "on_position_update", None)
        if callable(update):
            update(
                decision,
                PositionUpdate(
                    symbol=fill.symbol,
                    timestamp=fill.timestamp,
                    previous=previous,
                    current=current,
                    fill=fill,
                ),
            )
        self._positions[fill.symbol] = current
        self._drain(decision, context)

    def on_finish(self, context: StrategyContext) -> None:
        """Let the rule clean up, after the last bar.

        Args:
            context: Module 013's context at the final bar.

        Intents emitted here are recorded as declined rather than submitted:
        there is no bar left to execute them against, and an order that could
        never fill would appear in the ledger as a rejection the rule did not
        cause.
        """
        decision = self._ensure_context(context)
        finalize = getattr(self.strategy, "finalize", None)
        if callable(finalize):
            finalize(decision)
        for signal in decision.drain_signals():
            self.journal.record_signal(signal)
        stranded = decision.drain_intents()
        for intent in stranded:
            self.journal.record_declined(intent, DECLINED_AFTER_LAST_BAR)
        if stranded:
            decision.warn(
                f"{len(stranded)} order intent(s) were emitted from the strategy's finalize "
                "hook and were not submitted; no bar remains to execute against"
            )

    # -- snapshot and restore --------------------------------------------------

    def snapshot(self) -> RunnerSnapshot:
        """Return everything needed to resume this rule where it stands.

        Returns:
            The snapshot: the rule's verifiable state, the replay index and the
            session tracker's position. The journal is deliberately absent - it
            is an audit artefact rather than decision state, and a rule resumed
            from a snapshot must produce the same decisions whether or not the
            first half's records came with it.
        """
        index = self._context.index if self._context is not None else -1
        return RunnerSnapshot(
            state=self.state.snapshot(
                strategy_id=self.spec.strategy_id,
                strategy_version=self.spec.version,
                identity=self.spec.identity.fingerprint(),
                index=index,
            ),
            index=index,
            session_label=self._sessions.label if self._sessions is not None else "",
            session_active=self._sessions.active if self._sessions is not None else (),
        )

    def restore(self, snapshot: RunnerSnapshot) -> None:
        """Resume this rule from a snapshot.

        Args:
            snapshot: What :meth:`snapshot` produced.

        Raises:
            StrategyStateError: If the snapshot's digest does not match, or it
                was taken from a different strategy configuration. A ten/thirty
                crossover restored from a twelve/twenty-six snapshot would run,
                produce plausible numbers, and be neither strategy.
        """
        self.state.restore(
            snapshot.state,
            strategy_id=self.spec.strategy_id,
            identity=self.spec.identity.fingerprint(),
        )
        if self._sessions is not None:
            self._sessions.adopt(snapshot.session_label, snapshot.session_active)

    def reset(self) -> None:
        """Return the rule and the runner to their pre-run condition.

        Clears the state, the session tracker and the remembered positions, and
        starts a fresh journal. Called between walk-forward folds: a fold whose
        rule remembered the previous fold's regime is not a claim about that
        fold.
        """
        reset = getattr(self.strategy, "reset", None)
        if callable(reset):
            reset()
        else:  # pragma: no cover - BaseStrategy always provides reset
            self.state.reset()
        self.journal = StrategyJournal(self.journal.capacity)
        self._positions.clear()
        self._context = None
        if self._sessions is not None:
            self._sessions.reset()

    # -- internals -------------------------------------------------------------

    def _ensure_context(self, context: StrategyContext) -> DecisionContext:
        """Return the decision context for this run, building it once.

        Args:
            context: Module 013's context.

        Returns:
            The decision context. Built lazily because the engine context does
            not exist until the run does, and cached because the views inside it
            move with the cursor rather than being rebuilt.
        """
        if self._context is None:
            self._context = DecisionContext(spec=self.spec, state=self.state, engine=context)
        return self._context

    def _observe_session(self, decision: DecisionContext) -> None:
        """Tell the rule about a Module 008 session boundary, if there is one.

        Args:
            decision: The decision context at this bar.
        """
        if self._sessions is None:
            return
        event = self._sessions.observe(decision.now)
        decision.set_session(self._sessions.label)
        if event is None:
            return
        hook = getattr(self.strategy, "on_session", None)
        if callable(hook):
            hook(decision, event)

    def _drain(self, decision: DecisionContext, engine: StrategyContext) -> None:
        """Journal the conclusions and submit or decline the requests.

        Args:
            decision: The decision context at this bar.
            engine: Module 013's context, held on the stack rather than on the
                decision context - which is what keeps it out of a rule's reach.
        """
        for signal in decision.drain_signals():
            self.journal.record_signal(signal)
        for intent in decision.drain_intents():
            self._submit(intent, decision, engine)

    def _submit(
        self, intent: OrderIntent, decision: DecisionContext, engine: StrategyContext
    ) -> None:
        """Size one request and hand it to Module 013, or decline it.

        Args:
            intent: What the rule asked for.
            decision: The decision context at this bar.
            engine: Module 013's context.

        The only place in this package that submits anything. A declined request
        is journalled with its reason and never silently repaired - the runner
        does not substitute a size for one Module 015 declined to compute. An
        intent that reached here at all is warm:
        :meth:`~aqrp.strategies.context.DecisionContext.emit` refuses one before
        the warm-up bar.
        """
        if intent.defers_sizing:
            engine.submit(intent.to_engine_intent(quantity=None))
            self.journal.record_intent(intent)
            return
        result = resolve_sizing(
            intent.sizing,
            symbol=intent.instrument,
            side=intent.side,
            price=decision.price(intent.instrument),
            spec=self._spec_for(intent.instrument),
            equity=decision.equity,
            free_margin=decision.free_margin,
            stop_loss=intent.stop_loss,
            current_quantity=decision.quantity(intent.instrument),
        )
        if not result.available:
            self.journal.record_declined(intent, result.reason)
            return
        engine.submit(intent.to_engine_intent(quantity=result.quantity))
        self.journal.record_intent(intent)

    def _spec_for(self, symbol: str) -> TradingSpec:
        """Return an instrument's trading terms, or a generic specification.

        Args:
            symbol: The instrument.

        Returns:
            The declared terms, or a contract-size-one specification. The
            substitution is warned about once, at ``on_start``, rather than
            silently absorbed here.
        """
        declared = self._specs.get(symbol)
        if declared is not None:
            return declared
        return TradingSpec.equity(symbol)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"StrategyRunner({self.spec.identity}, journal={self.journal!r})"
