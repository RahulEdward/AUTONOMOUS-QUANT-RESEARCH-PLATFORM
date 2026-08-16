"""Module 016 - Strategy engine.

Turns what was knowable at an instant into what an explicitly declared rule
wants to do, and nothing further::

    from aqrp.strategies import (
        Dependencies,
        Signal,
        SignalStrategy,
        SizingInstruction,
        TargetPositionTranslator,
        run_strategy,
    )
    from aqrp.indicators import INDICATORS
    from aqrp.strategies.parameters import Parameter, ParameterSchema


    class Breakout(SignalStrategy):
        STRATEGY_ID = "channel_breakout"
        VERSION = "1.0.0"
        SUMMARY = "Long above the recent high, flat otherwise."
        PARAMETERS = ParameterSchema(
            parameters=(Parameter.integer("period", 20, "Channel length.", minimum=2),)
        )

        def declare(self, parameters):
            channel = INDICATORS.bind("donchian_channels", period=parameters.integer("period"))
            self._upper = channel.column_names()[0]
            return Dependencies(indicators=(channel,))

        def decide(self, context, symbol):
            return (
                Signal.LONG
                if context.price(symbol) > context.indicator_value(self._upper, symbol)
                else Signal.FLAT
            )


    run = run_strategy(
        Breakout(
            universe=("EURUSD",),
            period=55,
            translator=TargetPositionTranslator(
                sizing=SizingInstruction.risk_per_trade(0.01),
                stop_loss_fraction=0.02,
            ),
        ),
        data={"EURUSD": bars},
        specs={"EURUSD": spec},
    )

    run.result.summary()  # what happened to the orders that reached the book
    run.journal.counts()  # what the rule wanted, including what was declined

Eight properties hold everywhere in the package.

**A strategy is declared, not discovered.** Every rule states its universe, its
parameters and its indicator and feature dependencies before it runs, and its
identity is a digest over all of them plus the version of every indicator
convention it reads. Nothing here generates, mutates, ranks, selects, scores or
optimises a strategy; nothing explores a parameter space; ``period = 20`` means
exactly twenty and no framework here will ever try nineteen. This is enforced by
a boundary in ``architecture.yaml`` rather than requested, and recorded in
`ADR-0023 <../../../docs/adr/0023-a-strategy-is-declared-not-discovered.md>`_.

**Look-ahead is structurally impossible.** A rule never receives a dataset, a
frame or an array. It receives a
:class:`~aqrp.strategies.context.DecisionContext`, and every price reaches it
through Module 013's cursor-bounded views, which raise on any positive offset.
On top of that a rule may read only the instruments it declared and only the
columns it declared, so a dependency set is a fact about a run rather than a
description of one.

**A signal is not an order.** A rule concludes; a
:class:`~aqrp.strategies.translation.SignalTranslator` expresses the conclusion
as an :class:`~aqrp.strategies.intents.OrderIntent`. That split is what lets two
rules with identical signals be compared, and what lets one rule be run at two
sizings without editing a line of it.

**An intent is a request, and only a request.** Nothing in this package
executes, fills, prices, charges or moves a position. The runner hands Module 013
a proposal; the venue's terms, Module 013's risk controls, Module 015's thirteen
portfolio limits and Module 014's costs all still apply, and any of them may
refuse. A rule cannot size its way past a limit and cannot reach the order book
at all.

**Nothing is repaired.** A ``nan`` quantity, an infinite price, a stop above a
long entry, a limit price on a market order, a take-profit on a reduce-only
close, a duplicate intent identifier, a parameter outside its bounds, an
undeclared instrument: each is refused with a typed error naming what was wrong.
A framework that fixed any of them would be trading a rule nobody wrote.

**Warm-up is composed and enforced.** It is the longest of the declared
indicators' warm-ups, the features' composed warm-up and the rule's own history
requirement - never a constant an author wrote down. The runner refuses to call
a rule before it, and refuses to submit an intent from any hook before it.

**State is explicit, serialisable and verifiable.** All of a rule's state lives
in one :class:`~aqrp.strategies.state.StrategyState`. There is no module-level
mutable object here and no cache keyed on anything a rule can reach, so two
instances run side by side without seeing each other, and a rule resumed from a
digest-checked snapshot produces the same decisions a continuous run would.

**Determinism is a property, not an aspiration.** Identifiers are derived from
content rather than allocated from a counter, instruments are visited in sorted
order, and the per-bar and per-fill orderings are fixed. The same dataset, rule,
version, parameters and event sequence produce the same intents in the same
order, on another machine and in another year. Nothing here uses global
randomness; a rule that wants a draw takes a seed through its parameters.

Boundary
    Layer: **application**. It imports the kernel, the utilities, the domain
    and - within its own layer - :mod:`aqrp.features` and :mod:`aqrp.indicators`
    for its declared dependencies, :mod:`aqrp.engine` whose protocols it
    satisfies and whose bounded views it reuses, :mod:`aqrp.portfolio` whose
    sizing abstractions it asks for a quantity, and :mod:`aqrp.sessions` for
    session awareness. That is the whole list, and no member of it is
    reimplemented here: there is no rolling arithmetic, no calendar, no sizing
    formula and no accounting in this package.

    It may **not** import ``optimization``, ``validation``, ``ml``,
    ``experiments``, ``research``, ``knowledge``, ``memory`` or ``agents``, nor
    any package owned by a roadmap module numbered after 016. Declared in
    ``architecture.yaml`` and machine-checked.

Submodules:
    base: The two shapes a strategy is usually written in.
    catalogue: Four reference rules, which are fixtures rather than advice.
    context: What a rule may read, and the only thing it may ask for.
    enums: The module's closed choices - signals and sizing bases.
    errors: Typed failures, distinct from a refused order.
    events: What the lifecycle hooks are told.
    identity: Who a strategy is, and what makes two of them different.
    integration: Wiring one strategy into one backtest.
    intents: An order intent - everything a venue would need, nothing it decides.
    journal: What the rule concluded and asked for, kept so it can be checked.
    parameters: Typed parameters, reusing Module 012's declaration types.
    protocol: The one contract every strategy satisfies.
    registry: Name-to-implementation lookup, and deliberately nothing more.
    runner: Driving a strategy through a Module 013 replay.
    session: Session awareness, taken entirely from Module 008.
    signals: What a rule concluded, before anything is asked of a venue.
    sizing: Turning a sizing request into a proposal, through Module 015.
    spec: What a strategy declares about itself.
    state: Deterministic state, and the snapshot that proves it is complete.
    translation: Turning a conclusion into a request, by one stated rule.

See ``docs/STRATEGIES.md`` for the module's charter, semantics and limitations.
"""

from __future__ import annotations

from aqrp.strategies.base import BaseStrategy, SignalStrategy
from aqrp.strategies.catalogue import (
    REFERENCE_STRATEGIES,
    BuyAndHold,
    MomentumRoc,
    MovingAverageCrossover,
    RsiMeanReversion,
)
from aqrp.strategies.context import DecisionContext
from aqrp.strategies.enums import Signal, SizingMethod
from aqrp.strategies.errors import (
    IntentError,
    StrategyDefinitionError,
    StrategyError,
    StrategyParameterError,
    StrategyStateError,
    UniverseError,
    WarmupError,
)
from aqrp.strategies.events import PositionUpdate, SessionEvent
from aqrp.strategies.identity import StrategyIdentity, normalise_universe, validate_identifier
from aqrp.strategies.integration import StrategyRun, build_request, run_strategy
from aqrp.strategies.intents import INTENT_PURPOSES, OrderIntent, SizingInstruction
from aqrp.strategies.journal import (
    DEFAULT_JOURNAL_CAPACITY,
    DeclinedIntent,
    StrategyJournal,
)
from aqrp.strategies.parameters import (
    Constraint,
    Parameter,
    ParameterSchema,
    ParameterType,
    Relation,
    StrategyParameters,
)
from aqrp.strategies.protocol import (
    OPTIONAL_HOOKS,
    REQUIRED_MEMBERS,
    Strategy,
    StrategyLifecycle,
    describe_strategy,
    validate_strategy,
)
from aqrp.strategies.registry import (
    STRATEGIES,
    StrategyEntry,
    StrategyRegistry,
    register_strategy,
)
from aqrp.strategies.runner import DECLINED_AFTER_LAST_BAR, RunnerSnapshot, StrategyRunner
from aqrp.strategies.session import SessionTracker
from aqrp.strategies.signals import StrategySignal, normalise_metadata
from aqrp.strategies.sizing import resolve_sizing, sizer_for
from aqrp.strategies.spec import Dependencies, StrategySpec
from aqrp.strategies.state import StateSnapshot, StrategyState
from aqrp.strategies.translation import SignalTranslator, TargetPositionTranslator

__all__ = [
    "DECLINED_AFTER_LAST_BAR",
    "DEFAULT_JOURNAL_CAPACITY",
    "INTENT_PURPOSES",
    "OPTIONAL_HOOKS",
    "REFERENCE_STRATEGIES",
    "REQUIRED_MEMBERS",
    "STRATEGIES",
    "BaseStrategy",
    "BuyAndHold",
    "Constraint",
    "DecisionContext",
    "DeclinedIntent",
    "Dependencies",
    "IntentError",
    "MomentumRoc",
    "MovingAverageCrossover",
    "OrderIntent",
    "Parameter",
    "ParameterSchema",
    "ParameterType",
    "PositionUpdate",
    "Relation",
    "RsiMeanReversion",
    "RunnerSnapshot",
    "SessionEvent",
    "SessionTracker",
    "Signal",
    "SignalStrategy",
    "SignalTranslator",
    "SizingInstruction",
    "SizingMethod",
    "StateSnapshot",
    "Strategy",
    "StrategyDefinitionError",
    "StrategyEntry",
    "StrategyError",
    "StrategyIdentity",
    "StrategyJournal",
    "StrategyLifecycle",
    "StrategyParameterError",
    "StrategyParameters",
    "StrategyRegistry",
    "StrategyRun",
    "StrategyRunner",
    "StrategySignal",
    "StrategySpec",
    "StrategyState",
    "StrategyStateError",
    "TargetPositionTranslator",
    "UniverseError",
    "WarmupError",
    "build_request",
    "describe_strategy",
    "normalise_metadata",
    "normalise_universe",
    "register_strategy",
    "resolve_sizing",
    "run_strategy",
    "sizer_for",
    "validate_identifier",
    "validate_strategy",
]
